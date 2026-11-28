from functools import lru_cache

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url


_DEFAULT_CORS_ORIGINS = ["http://localhost:3000", "http://localhost:5173"]


class CorsSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    cors_allowed_origins: list[str] = Field(
        default_factory=lambda: list(_DEFAULT_CORS_ORIGINS)
    )


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: SecretStr
    jwt_secret_key: SecretStr
    jwt_access_token_expire_minutes: int = Field(default=1440, gt=0, le=1440)
    cors_allowed_origins: list[str] = Field(
        default_factory=lambda: list(_DEFAULT_CORS_ORIGINS)
    )
    port: int = 5000
    openai_api_key: SecretStr | None = None
    openai_model: str = "gpt-4o-mini"
    analytics_min_events: int = Field(default=12, ge=1)
    analytics_min_active_students: int = Field(default=3, ge=1)
    analytics_min_new_events: int = Field(default=8, ge=1)

    @field_validator("jwt_secret_key")
    @classmethod
    def validate_jwt_secret_key(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value().encode("utf-8")) < 32:
            raise ValueError("JWT_SECRET_KEY must contain at least 32 bytes")
        return value

    @property
    def async_database_url(self) -> str:
        url = make_url(self.database_url.get_secret_value())
        if url.drivername in {"postgres", "postgresql"}:
            url = url.set(drivername="postgresql+asyncpg")

        query = dict(url.query)
        if "sslmode" in query and "ssl" not in query:
            query["ssl"] = query.pop("sslmode")
        else:
            query.pop("sslmode", None)

        return url.set(query=query).render_as_string(hide_password=False)


@lru_cache
def get_settings() -> Settings:
    return Settings()


@lru_cache
def get_cors_allowed_origins() -> list[str]:
    return CorsSettings().cors_allowed_origins