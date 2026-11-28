from app.config import Settings
from starlette.middleware.cors import CORSMiddleware


def make_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "_env_file": None,
        "database_url": "postgresql://user:password@db.example/tsdb",
        "jwt_secret_key": "unit-test-signing-secret-that-is-long-enough",
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


def test_postgres_url_is_converted_for_asyncpg_and_keeps_ssl() -> None:
    settings = make_settings(
        database_url="postgres://user:password@db.example:31515/tsdb?sslmode=require"
    )

    assert settings.async_database_url == (
        "postgresql+asyncpg://user:password@db.example:31515/tsdb?ssl=require"
    )


def test_openai_model_defaults_to_cost_efficient_model_and_can_be_overridden() -> None:
    settings = make_settings()
    custom_model_settings = make_settings(openai_model="custom-model")

    assert settings.openai_model == "gpt-4o-mini"
    assert custom_model_settings.openai_model == "custom-model"


def test_class_analytics_thresholds_default_and_can_be_configured() -> None:
    settings = make_settings()
    custom_settings = make_settings(
        analytics_min_events=24,
        analytics_min_active_students=5,
        analytics_min_new_events=12,
    )

    assert settings.analytics_min_events == 12
    assert settings.analytics_min_active_students == 3
    assert settings.analytics_min_new_events == 8
    assert custom_settings.analytics_min_events == 24
    assert custom_settings.analytics_min_active_students == 5
    assert custom_settings.analytics_min_new_events == 12


def test_local_access_token_defaults_to_one_day() -> None:
    assert make_settings().jwt_access_token_expire_minutes == 1440


def test_cors_middleware_uses_configured_spa_origins() -> None:
    from app.main import create_app

    settings = make_settings(
        cors_allowed_origins=["http://localhost:5173", "https://app.example.com"],
    )

    app = create_app(settings)
    cors_middleware = next(
        middleware
        for middleware in app.user_middleware
        if middleware.cls is CORSMiddleware
    )

    assert cors_middleware.kwargs["allow_origins"] == [
        "http://localhost:5173",
        "https://app.example.com",
    ]