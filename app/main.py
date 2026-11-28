from contextlib import asynccontextmanager
from typing import AsyncIterator

import httpx
from fastapi import FastAPI
from openai import AsyncOpenAI
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.auth import Auth0TokenVerifier
from app.config import Settings, get_settings
from app.routes.auth import router as auth_router
from app.routes.classes import router as classes_router


def create_app(settings: Settings | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app_settings = settings or get_settings()
        engine = create_async_engine(
            app_settings.async_database_url, pool_pre_ping=True
        )
        http_client = httpx.AsyncClient(timeout=10.0)
        api_key = app_settings.openai_api_key
        openai_client = (
            AsyncOpenAI(api_key=api_key.get_secret_value())
            if api_key and api_key.get_secret_value().strip()
            else None
        )

        app.state.session_factory = async_sessionmaker(engine, expire_on_commit=False)
        app.state.auth0_verifier = Auth0TokenVerifier(
            issuer=app_settings.auth0_issuer,
            audience=app_settings.token_audience,
            http_client=http_client,
        )
        app.state.openai_client = openai_client
        app.state.auth0_claims_namespace = app_settings.auth0_claims_namespace
        try:
            yield
        finally:
            await http_client.aclose()
            if openai_client is not None:
                await openai_client.close()
            await engine.dispose()

    app = FastAPI(title="HackEPS API", lifespan=lifespan)
    app.include_router(auth_router)
    app.include_router(classes_router)
    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:app", host="0.0.0.0", port=get_settings().port)