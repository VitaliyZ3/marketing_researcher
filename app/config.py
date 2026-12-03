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
    openai_api_key: SecretStr | None = None
    openai_image_model: str = "gpt-image-2.5-sunburst"
    openai_image_quality: str = "medium"
    openai_timeout_seconds: int = 180
    # Ціни за 1M токенів (gpt-image-2.5-sunburst, станом на 2026-12-03)
    openai_price_text_input_per_m: float = 5.0
    openai_price_image_output_per_m: float = 30.0
    max_images_per_run: int = 4
    data_dir: Path = Path("./data")

    @property
    def db_path(self) -> Path:
        return self.data_dir / "app.db"

    @property
    def exports_dir(self) -> Path:
        return self.data_dir / "exports"

    @property
    def images_dir(self) -> Path:
        return self.data_dir / "images"

    @property
    def has_openai_key(self) -> bool:
        return bool(self.openai_api_key and self.openai_api_key.get_secret_value().strip())

    @property
    def has_token(self) -> bool:
        return bool(self.claude_code_oauth_token and self.claude_code_oauth_token.get_secret_value().strip())


@lru_cache
def get_settings() -> Settings:
    return Settings()
