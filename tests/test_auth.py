import json
import time

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from app.auth import Auth0TokenVerifier


@pytest.fixture
def signing_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def make_token(
    signing_key: rsa.RSAPrivateKey,
    *,
    audience: str = "https://api.example.com",
) -> str:
    now = int(time.time())
    return jwt.encode(
        {
            "sub": "auth0|test-user",
            "iat": now,
            "exp": now + 60,
            "aud": audience,
            "iss": "https://tenant.example.com/",
        },
        signing_key,
        algorithm="RS256",
        headers={"kid": "test-key"},
    )


def make_verifier(
    signing_key: rsa.RSAPrivateKey,
) -> tuple[Auth0TokenVerifier, httpx.AsyncClient]:
    public_jwk = json.loads(
        jwt.algorithms.RSAAlgorithm.to_jwk(signing_key.public_key())
    )
    public_jwk.update({"kid": "test-key", "use": "sig", "alg": "RS256"})

    def serve_jwks(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"keys": [public_jwk]})

    client = httpx.AsyncClient(transport=httpx.MockTransport(serve_jwks))
    verifier = Auth0TokenVerifier(
        issuer="https://tenant.example.com/",
        audience="https://api.example.com",
        http_client=client,
    )
    return verifier, client


@pytest.mark.asyncio
async def test_verifies_valid_auth0_access_token(
    signing_key: rsa.RSAPrivateKey,
) -> None:
    verifier, client = make_verifier(signing_key)
    try:
        claims = await verifier.verify(make_token(signing_key))
        assert claims["sub"] == "auth0|test-user"
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_rejects_token_with_wrong_audience(
    signing_key: rsa.RSAPrivateKey,
) -> None:
    verifier, client = make_verifier(signing_key)
    try:
        with pytest.raises(jwt.InvalidAudienceError):
            await verifier.verify(
                make_token(signing_key, audience="https://other.example.com")
            )
    finally:
        await client.aclose()