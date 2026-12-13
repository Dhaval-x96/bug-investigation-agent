from bugagent.tools.search import vector_search, keyword_search, hybrid_search 

REPO_ID = "8526cd6a-e936-4c99-a18a-2415312c0c27"  # get it from: SELECT repo_id, git_url, status FROM rag.repo;
QUERY = "too many values to unpack"

print("\nVector search results:\n")
rows = vector_search(REPO_ID, QUERY, limit=10)
for chunk_id, path, symbol, start, end, text, distance in rows:
    print(f"{distance:.3f}  {path}:{start}-{end}  {symbol}")

print("\n\nKeyword search results:\n")
rows = keyword_search(REPO_ID, QUERY, limit=10)
for chunk_id, path, symbol, start, end, text, rank in rows:
    print(f"{rank:.3f}  {path}:{start}-{end}  {symbol}")

print("\n\nHybrid search results:\n")
rows = hybrid_search(REPO_ID, QUERY, limit=10)
for chunk_id, path, symbol, start, end, text, distance in rows:
    print(f"{distance:.3f}  {path}:{start}-{end}  {symbol}")