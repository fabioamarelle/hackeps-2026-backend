import asyncio
import time
from typing import Any

import httpx
import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer


class Auth0TokenVerifier:
    def __init__(
        self,
        *,
        issuer: str,
        audience: str,
        http_client: httpx.AsyncClient,
        cache_ttl_seconds: int = 3600,
    ) -> None:
        self.issuer = issuer
        self.audience = audience
        self.jwks_uri = f"{issuer}.well-known/jwks.json"
        self.http_client = http_client
        self.cache_ttl_seconds = cache_ttl_seconds
        self._jwks: list[dict[str, Any]] = []
        self._jwks_expires_at = 0.0
        self._jwks_lock = asyncio.Lock()

    async def _get_signing_key(self, key_id: str) -> Any:
        async with self._jwks_lock:
            matching_key = next(
                (key for key in self._jwks if key.get("kid") == key_id), None
            )
            if time.monotonic() >= self._jwks_expires_at or matching_key is None:
                response = await self.http_client.get(self.jwks_uri)
                response.raise_for_status()
                try:
                    jwks = response.json()
                    keys = jwks.get("keys")
                except (AttributeError, ValueError) as error:
                    raise jwt.InvalidTokenError("Invalid Auth0 JWKS response") from error
                if not isinstance(keys, list) or not all(
                    isinstance(key, dict) for key in keys
                ):
                    raise jwt.InvalidTokenError("Invalid Auth0 JWKS response")
                self._jwks = keys
                self._jwks_expires_at = time.monotonic() + self.cache_ttl_seconds
                matching_key = next(
                    (key for key in self._jwks if key.get("kid") == key_id), None
                )

            if matching_key is None:
                raise jwt.InvalidTokenError("Signing key not found")
            return jwt.PyJWK.from_dict(matching_key).key

    async def verify(self, token: str) -> dict[str, Any]:
        header = jwt.get_unverified_header(token)
        key_id = header.get("kid")
        if header.get("alg") != "RS256" or not isinstance(key_id, str):
            raise jwt.InvalidTokenError("Unsupported token signing algorithm")

        signing_key = await self._get_signing_key(key_id)
        claims = jwt.decode(
            token,
            signing_key,
            algorithms=["RS256"],
            audience=self.audience,
            issuer=self.issuer,
            options={"require": ["exp", "iat", "sub"]},
        )
        if not isinstance(claims.get("sub"), str) or not claims["sub"]:
            raise jwt.InvalidTokenError("Token subject is missing")
        return claims


bearer_scheme = HTTPBearer(auto_error=False)


async def get_current_claims(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> dict[str, Any]:
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Bearer token required",
            headers={"WWW-Authenticate": "Bearer"},
        )

    verifier: Auth0TokenVerifier = request.app.state.auth0_verifier
    try:
        return await verifier.verify(credentials.credentials)
    except httpx.HTTPError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Unable to retrieve Auth0 signing keys",
        ) from error
    except jwt.PyJWTError as error:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid access token",
            headers={"WWW-Authenticate": "Bearer"},
        ) from error