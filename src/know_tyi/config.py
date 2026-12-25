"""Runtime configuration for KnowTyi loaded from environment variables."""

from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed application settings with zero hardcoded OS-specific user paths."""

    model_config = SettingsConfigDict(
        env_prefix="KNOW_TYI_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    host: str = "127.0.0.1"
    port: int = 8765
    data_dir: Path = Field(default=Path("./data"))
    db_path: Path | None = None
    api_token: str = ""
    local_workers: int = Field(default=2, ge=1, le=16)
    bulk_workers: int = Field(default=3, ge=1, le=16)
    import_roots: str = ""
    max_agent_sessions: int = Field(default=3, ge=1, le=16)
    embed_backend: str = "local"
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = ""
    agy_model: str = "flash"
    lease_seconds: int = Field(default=180, ge=30, le=3600)
    max_upload_mb: int = Field(default=200, ge=1, le=2048)

    @property
    def resolved_data_dir(self) -> Path:
        return self.data_dir.expanduser().resolve()

    @property
    def resolved_db_path(self) -> Path:
        if self.db_path is not None:
            return self.db_path.expanduser().resolve()
        return self.resolved_data_dir / "know_tyi.db"

    @property
    def blobs_dir(self) -> Path:
        return self.resolved_data_dir / "blobs"

    @property
    def thumbs_dir(self) -> Path:
        return self.resolved_data_dir / "thumbs"

    @property
    def runtime_dir(self) -> Path:
        return self.resolved_data_dir / "runtime"

    @property
    def sessions_registry_path(self) -> Path:
        return self.runtime_dir / "antigravity_sessions.json"

    @property
    def allowed_import_roots(self) -> list[Path]:
        if not self.import_roots.strip():
            return []
        return [Path(p.strip()).expanduser().resolve() for p in self.import_roots.split(",") if p.strip()]

    @property
    def public_base_url(self) -> str:
        display_host = "127.0.0.1" if self.host in {"0.0.0.0", "::"} else self.host
        return f"http://{display_host}:{self.port}"

    def ensure_dirs(self) -> None:
        for path in (
            self.resolved_data_dir,
            self.resolved_db_path.parent,
            self.blobs_dir,
            self.thumbs_dir,
            self.runtime_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)


def get_settings() -> Settings:
    settings = Settings()
    settings.ensure_dirs()
    return settings
