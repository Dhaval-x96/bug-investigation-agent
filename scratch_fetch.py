from bugagent.config import settings
from bugagent.input import GitHubIssueSource, IssueRef
from src.bugagent.repo.services import RepoManager
from src.bugagent.repo.chunker import chunk_file
from pathlib import Path
from bugagent.repo.services import Indexer
from src.bugagent.tools.code_tools import CodeTools
from src.bugagent.tools.models import CodeSearchInput, GitLogInput

from bugagent.tools.models import FindCallersInput


ref = IssueRef.from_url("https://github.com/psf/requests/issues/6000")
issue = GitHubIssueSource(settings.github_token).fetch(ref)

# print(issue.title)
# print(issue.commit)
# print(issue.body[:300])


ws = RepoManager(settings.bugagent_repos_dir).prepare(issue)
# print(ws.local_path, ws.commit, ws.repo_url)


# chunks = chunk_file(ws.local_path, Path("requests/sessions.py"))
# for c in chunks[:5]:
#     print(c.symbol_type, c.symbol_name, c.start_line, c.end_line)


# from bugagent.repo.services import Indexer

# total = Indexer().index(ws)
# print("chunks indexed:", total.chunks)

# out = CodeTools(ws).code_search(CodeSearchInput(query="too many values to unpack"))
# print("error:", out.error)
# for h in out.hits:
#     print(f"{h.score:.4f}  {h.file_path}:{h.start_line}-{h.end_line}  {h.function_name}")



# log = CodeTools(ws).git_log(GitLogInput(file_path="requests/utils.py", limit=5))
# print("error:", log.error)
# for c in log.commits:
#     print(c.hash, c.date, c.lines_changed, c.message)



# callers = CodeTools(ws).find_callers(FindCallersInput(function_name="to_key_val_list"))
# print("error:", callers.error)
# for s in callers.call_sites:
    # print(f"{s.file_path}:{s.line}  in {s.caller}  ->  {s.line_text}")

from langchain_core.messages import HumanMessage

from bugagent.agent.graph import build_graph
from bugagent.agent.prompts import issue_message

graph = build_graph(CodeTools(ws))
# final = graph.invoke(
#     {
#         "issue": issue,
#         "messages": [HumanMessage(content=issue_message(issue.title, issue.body or ""))],
#         "files_read": {},
#         "steps": 0,
#         "input_tokens": 0,
#         "output_tokens": 0,
#         "cost_usd": 0.0,
#         "stop_reason": None,
#         "validation_retries": 0,
#         "report": None,
#     },
#     config={"recursion_limit": 50},
# )

# # which tools the agent called, in order
# for m in final["messages"]:
#     for c in getattr(m, "tool_calls", None) or []:
#         print("TOOL:", c["name"], c["args"])

# print(final["report"].model_dump_json(indent=2))

with open("agent_graph.png", "wb") as f:
    f.write(graph.get_graph().draw_mermaid_png())