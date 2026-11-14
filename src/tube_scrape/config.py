from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration, read from ``TUBE_*`` environment variables or ``.env``."""

    model_config = SettingsConfigDict(env_prefix="TUBE_", env_file=".env", extra="ignore")

    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)
    download_dir: Path = Path("downloads")
    max_concurrent_downloads: int = Field(default=2, ge=1, le=16)
    job_ttl_seconds: int = Field(default=3600, ge=60)
    max_duration_seconds: int = Field(default=4 * 3600, ge=0)
    js_runtimes: str = "deno,node"

    @property
    def js_runtime_list(self) -> list[str]:
        return [r.strip() for r in self.js_runtimes.split(",") if r.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
