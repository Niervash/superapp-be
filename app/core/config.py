from functools import lru_cache
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    APP_NAME: str = "Super App Absensi"
    DATABASE_URL: str = "postgresql+psycopg://superapp:superapp_dev_password@localhost:5432/superapp_absensi"
    JWT_SECRET: str = "change-this-to-a-long-random-secret-in-production"
    JWT_ALGORITHM: str = "HS256"
    JWT_EXPIRE_MINUTES: int = 720
    COOKIE_NAME: str = "superapp_session"
    COOKIE_SECURE: bool = False
    CORS_ORIGINS: str = "https://superapp-teal.vercel.app/,http://localhost:5173,http://127.0.0.1:5173"

    SEED_ADMIN_NAME: str = "Administrator"
    SEED_ADMIN_USERNAME: str = "admin"
    SEED_ADMIN_PASSWORD: str = "admin12345"

    SARPRAS_TEMPLATE_PATH: str = ""
    ARSIP_UPLOAD_DIR: str = "storage/arsip-surat"
    ARSIP_MAX_DOCUMENT_MB: int = 10

    @field_validator("DATABASE_URL", mode="before")
    @classmethod
    def normalize_database_url(cls, value: str) -> str:
        if value.startswith("postgres://"):
            return value.replace("postgres://", "postgresql+psycopg://", 1)
        if value.startswith("postgresql://") and "+psycopg" not in value:
            return value.replace("postgresql://", "postgresql+psycopg://", 1)
        return value

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip().rstrip("/") for origin in self.CORS_ORIGINS.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
