"""Vector and keyword search over the indexed chunks of one repo. Read-only."""

from sentence_transformers import SentenceTransformer

from bugagent.db import get_pg_connection

model = SentenceTransformer("all-MiniLM-L6-v2")

RRF_K=60
KEYWORD_WEIGHT=0.5



def hybrid_search(repo_id: str, query: str, limit: int = 30) -> list[tuple]:
    """Return the `limit` chunks of the repo that best match the query, using a hybrid approach.

    Each row is (chunk_id, file_path, symbol_name, start_line, end_line,
    chunk_text, distance), ordered by a combined score. Lower score means
    a closer match.

    The combined score is computed as:
        combined_score = RRF_K / (RRF_K + rank) + KEYWORD_WEIGHT * distance
    where rank is the rank from keyword search (higher is better) and distance is the cosine distance from vector search (lower is better). The RRF_K and KEYWORD_WEIGHT constants can be adjusted to tune the balance between keyword and vector search.
    """
    vector_rows = vector_search(repo_id, query, limit)
    keyword_rows = keyword_search(repo_id, query, limit)


    scores =  {}
    rows = {}

    for rank, row in enumerate(vector_rows, start=1):
        chunk_id = row[0]
        scores[chunk_id] = scores.get(chunk_id, 0) + 1 / (RRF_K + rank)
        rows.setdefault(chunk_id, row)

    for rank, row in enumerate(keyword_rows, start=1):
        chunk_id = row[0]
        scores[chunk_id] = scores.get(chunk_id, 0) + KEYWORD_WEIGHT / (RRF_K + rank)
        rows.setdefault(chunk_id, row)


    ranked = sorted(scores, key=scores.get, reverse=True)[:limit]
    return [rows[cid][:6] + (scores[cid],) for cid in ranked]





def vector_search(repo_id: str, query: str, limit: int = 30) -> list[tuple]:
    """Return the `limit` chunks of the repo closest to the query.

    Each row is (chunk_id, file_path, symbol_name, start_line, end_line,
    chunk_text, distance), ordered by cosine distance. Lower distance means
    a closer match.
    """
    vector = model.encode(query).tolist()
    conn = get_pg_connection()
    try:
        with conn, conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT c.chunk_id, f.file_path, c.symbol_name,
                       c.start_line, c.end_line, c.chunk_text,
                       e.embedding <=> %s::vector AS distance
                FROM rag.embedding e
                JOIN rag.chunks c ON c.chunk_id = e.chunk_id
                JOIN rag.files f ON f.file_id = c.file_id
                WHERE f.repo_id = %s
                ORDER BY distance
                LIMIT %s
                """,
                (vector, repo_id, limit),
            )
            return cursor.fetchall()
    finally:
        conn.close()


def keyword_search(repo_id: str, query: str, limit: int = 30) -> list[tuple]:
    """Return the `limit` chunks of the repo that best match the query words.

    Each row is (chunk_id, file_path, symbol_name, start_line, end_line,
    chunk_text, rank), ordered by rank. Higher rank means a better match.

    A chunk matches if it has ANY of the query words (OR, not AND): issue
    text is a long sentence, and no single chunk holds every word of it.
    Chunks with more of the words rank higher.
    """
    conn = get_pg_connection()
    try:
        with conn, conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT c.chunk_id, f.file_path, c.symbol_name,
                       c.start_line, c.end_line, c.chunk_text,
                       ts_rank_cd(c.text_search, q) AS rank
                FROM rag.chunks c
                JOIN rag.files f ON f.file_id = c.file_id,
                     to_tsquery('simple', replace(plainto_tsquery('english', %s)::text, '&', '|')) q
                WHERE f.repo_id = %s AND c.text_search @@ q
                ORDER BY rank DESC
                LIMIT %s
                """,
                (query, repo_id, limit),
            )
            return cursor.fetchall()
    finally:
        conn.close()


def find_repo_id(repo_url: str, commit: str) -> str | None:
    """Return the repo_id indexed at this exact commit, or None if not indexed."""
    conn = get_pg_connection()
    try:
        with conn, conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT repo_id FROM rag.repo
                WHERE git_url = %s AND indexed_commit = %s AND status = 'DONE'
                LIMIT 1
                """,
                (repo_url, commit),
            )
            row = cursor.fetchone()
            return row[0] if row else None
    finally:
        conn.close()