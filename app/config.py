from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: SecretStr
    auth0_domain: str
    auth0_audience: str | None = None
    auth0_claims_namespace: str = "https://hackeps.example/"
    app_base_url: str = "http://localhost:5000"
    port: int = 5000
    openai_api_key: SecretStr | None = None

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

    @property
    def auth0_issuer(self) -> str:
        domain = (
            self.auth0_domain.strip()
            .removeprefix("https://")
            .removeprefix("http://")
        )
        return f"https://{domain.rstrip('/')}/"

    @property
    def token_audience(self) -> str:
        return self.auth0_audience or self.app_base_url.rstrip("/")


@lru_cache
def get_settings() -> Settings:
    return Settings()