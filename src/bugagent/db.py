"""Postgres connection for the RAG tables (rag.*) and the agent schema."""

import psycopg2
from psycopg2.extensions import connection

from bugagent.config import settings


def get_pg_connection() -> connection:
    """Open a new connection to settings.database_url. The caller closes it."""
    return psycopg2.connect(settings.database_url)
