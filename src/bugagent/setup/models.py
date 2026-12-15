"""Inputs of the setup agent's tools, and its final result."""

from typing import Literal

from pydantic import BaseModel, Field

DEFAULT_TEST_COMMAND = "python -m pytest --collect-only -q -p no:cacheprovider"


class StartInput(BaseModel):
    base_image: str = Field(description="Docker image to start from, e.g. python:3.7-slim")


class CommandInput(BaseModel):
    command: str = Field(description="Shell command to run inside the container, in /repo")


class CheckReadyInput(BaseModel):
    test_command: str = Field(
        default=DEFAULT_TEST_COMMAND,
        description="Command that collects the tests without running them",
    )


class FinishInput(BaseModel):
    status: Literal["ready", "gave_up"]
    test_command: str = Field(
        default=DEFAULT_TEST_COMMAND,
        description="The collect command that passed with check_ready",
    )
    notes: str = Field(
        default="",
        description="Short notes for whoever runs tests next, e.g. tests that need network",
    )


class SetupResult(BaseModel):
    status: Literal["ready", "gave_up", "failed"]
    image: str | None = None
    dockerfile: str | None = None
    test_command: str | None = None
    notes: str = ""
    error: str = ""
    steps: int = 0
    cost_usd: float = 0.0
    stop_reason: str = ""
