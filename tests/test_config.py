from app.config import Settings


def test_postgres_url_is_converted_for_asyncpg_and_keeps_ssl() -> None:
    settings = Settings(
        _env_file=None,
        database_url="postgres://user:password@db.example:31515/tsdb?sslmode=require",
        auth0_domain="tenant.example.com",
    )

    assert settings.async_database_url == (
        "postgresql+asyncpg://user:password@db.example:31515/tsdb?ssl=require"
    )


def test_app_base_url_is_used_as_default_token_audience() -> None:
    settings = Settings(
        _env_file=None,
        database_url="postgresql://user:password@db.example/tsdb",
        auth0_domain="tenant.example.com",
        app_base_url="http://localhost:5000/",
    )

    assert settings.token_audience == "http://localhost:5000"


def test_explicit_auth0_audience_takes_precedence() -> None:
    settings = Settings(
        _env_file=None,
        database_url="postgresql://user:password@db.example/tsdb",
        auth0_domain="tenant.example.com",
        auth0_audience="https://api.example.com",
        app_base_url="http://localhost:5000",
    )

    assert settings.token_audience == "https://api.example.com"