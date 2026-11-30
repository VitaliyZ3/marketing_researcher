from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    claude_code_oauth_token: SecretStr | None = None
    claude_model: str = "claude-sonnet-5-5"
    claude_max_turns_research: int = 20
    claude_max_turns_simple: int = 5
    claude_timeout_seconds: int = 900
    claude_cli_path: str | None = None
    data_dir: Path = Path("./data")

    @property
    def db_path(self) -> Path:
        return self.data_dir / "app.db"

    @property
    def exports_dir(self) -> Path:
        return self.data_dir / "exports"

    @property
    def has_token(self) -> bool:
        return bool(self.claude_code_oauth_token and self.claude_code_oauth_token.get_secret_value().strip())


@lru_cache
def get_settings() -> Settings:
    return Settings()
