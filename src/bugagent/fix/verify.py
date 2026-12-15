"""Verify: plain code, no LLM. Does the patch work on its own, in a clean container?

1. Fresh container from the setup image (no network).
2. Put in only the new test -> it must FAIL on the old code.
3. Run the old tests on the old code -> remember which already fail.
4. Put in only the patched source files -> the new test must PASS,
   and no old test that passed before may fail now.
"""

from typing import Literal

from pydantic import BaseModel

from bugagent.fix.agent import FAILED_RE, PYTEST, TEST_TIMEOUT_S, _is_protected, _tail
from bugagent.fix.models import FixResult
from bugagent.sandbox.fix_container import FixContainer
from bugagent.setup.models import SetupResult


class VerifyResult(BaseModel):
    status: Literal["verified", "failed"]
    reason: str = ""
    regressions: list[str] = []
    output: str = ""


def verify(setup: SetupResult, fix: FixResult) -> VerifyResult:
    def failed(reason: str, output: str = "", regressions: list[str] | None = None) -> VerifyResult:
        return VerifyResult(status="failed", reason=reason, output=output, regressions=regressions or [])

    if fix.status != "fixed" or not fix.test_path or not fix.new_contents:
        return failed("Nothing to verify: the fix step did not produce a fix.")
    touched = [p for p in fix.new_contents if _is_protected(p)]
    if touched:
        return failed(f"Patch touches test, config or CI files: {touched}")

    fc = FixContainer(setup.image)
    started = fc.start()
    if started.exit_code != 0:
        return failed("Could not start the container.", _tail(started))
    try:
        test = f"{PYTEST} {fix.test_path}"
        old = f"{PYTEST} {fix.regression_tests}" if fix.regression_tests else None

        # old code + new test: must fail on an assertion
        fc.write(fix.test_path, fix.test_code)
        r = fc.exec(test, timeout=TEST_TIMEOUT_S)
        if r.exit_code != 1:
            return failed("New test does not fail on the old code.", _tail(r))

        baseline: set[str] = set()
        if old:
            rb = fc.exec(old, timeout=TEST_TIMEOUT_S)
            if rb.exit_code not in (0, 1):
                return failed("Old tests do not run on the old code.", _tail(rb))
            baseline = set(FAILED_RE.findall(rb.stdout))

        # apply the patch: only the changed source files
        for path, content in fix.new_contents.items():
            w = fc.write(path, content)
            if w.exit_code != 0:
                return failed(f"Could not write {path}.", _tail(w))

        r = fc.exec(test, timeout=TEST_TIMEOUT_S)
        if r.exit_code != 0:
            return failed("New test does not pass with the patch.", _tail(r))

        if old:
            ra = fc.exec(old, timeout=TEST_TIMEOUT_S)
            if ra.exit_code not in (0, 1):
                return failed("Old tests no longer run with the patch.", _tail(ra))
            new_failures = sorted(set(FAILED_RE.findall(ra.stdout)) - baseline)
            if new_failures:
                return failed("Patch breaks old tests.", _tail(ra), new_failures)

        return VerifyResult(status="verified", output=_tail(r, 500))
    finally:
        fc.close()
