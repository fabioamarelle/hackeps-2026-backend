from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI
from openai import AsyncOpenAI
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from starlette.middleware.cors import CORSMiddleware

from app.config import Settings, get_cors_allowed_origins, get_settings
from app.routes.analytics import router as analytics_router
from app.routes.auth import router as auth_router
from app.routes.classes import router as classes_router
from app.routes.tasks import router as tasks_router


def create_app(settings: Settings | None = None) -> FastAPI:
    cors_allowed_origins = (
        settings.cors_allowed_origins if settings else get_cors_allowed_origins()
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app_settings = settings or get_settings()
        engine = create_async_engine(
            app_settings.async_database_url, pool_pre_ping=True
        )
        api_key = app_settings.openai_api_key
        openai_client = (
            AsyncOpenAI(
                api_key=api_key.get_secret_value(),
                timeout=30.0,
                max_retries=1,
            )
            if api_key and api_key.get_secret_value().strip()
            else None
        )

        app.state.session_factory = async_sessionmaker(engine, expire_on_commit=False)
        app.state.jwt_secret_key = app_settings.jwt_secret_key.get_secret_value()
        app.state.jwt_access_token_expire_minutes = (
            app_settings.jwt_access_token_expire_minutes
        )
        app.state.openai_client = openai_client
        app.state.openai_model = app_settings.openai_model
        app.state.analytics_min_events = app_settings.analytics_min_events
        app.state.analytics_min_active_students = (
            app_settings.analytics_min_active_students
        )
        app.state.analytics_min_new_events = app_settings.analytics_min_new_events

        # Auto-run idempotent schema migrations to ensure DB columns exist
        try:
            async with engine.begin() as conn:
                from sqlalchemy import text
                await conn.execute(text("""
                    ALTER TABLE student_task_progress
                        ADD COLUMN IF NOT EXISTS started_at TIMESTAMPTZ,
                        ADD COLUMN IF NOT EXISTS teacher_grade NUMERIC(3, 1),
                        ADD COLUMN IF NOT EXISTS teacher_feedback TEXT,
                        ADD COLUMN IF NOT EXISTS graded_by UUID REFERENCES users(id) ON DELETE SET NULL,
                        ADD COLUMN IF NOT EXISTS graded_at TIMESTAMPTZ;

                    ALTER TABLE class_ai_insights
                        ALTER COLUMN task_id DROP NOT NULL;
                """))
        except Exception as e:
            print("Auto-migration warning:", e)
        try:
            yield
        finally:
            if openai_client is not None:
                await openai_client.close()
            await engine.dispose()

    app = FastAPI(title="HackEPS API", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_allowed_origins,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["Authorization", "Content-Type"],
    )
    app.include_router(auth_router)
    app.include_router(classes_router)
    app.include_router(tasks_router)
    app.include_router(analytics_router)
    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:app", host="0.0.0.0", port=get_settings().port)