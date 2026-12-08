"""Settings and limits, read from environment / .env."""

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict
from dotenv import load_dotenv

load_dotenv()

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    anthropic_api_key: str = ""
    github_token: str = ""
    database_url: str = "postgresql://postgres:postgres@localhost:5432/rag"

    bugagent_model: str = "claude-sonnet-5-5"
    bugagent_max_steps: int = 15
    bugagent_max_tokens: int = 200_000
    bugagent_max_cost_usd: float = 0.50
    bugagent_tool_timeout_s: int = 30
    bugagent_repos_dir: Path = Path(".repos")

    read_file_max_lines: int = 200
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"


settings = Settings()
