from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.auth import get_current_claims
from app.main import app
from app.routes.auth import signup
from app.schemas.auth import LoginRequest, SignupRequest
from app.security import create_access_token, hash_password, verify_password


class FakeSession:
    def __init__(self, scalar_results: list[object | None]) -> None:
        self.scalar_results = iter(scalar_results)
        self.added: list[object] = []
        self.commits = 0
        self.rollbacks = 0

    async def scalar(self, statement: object) -> object | None:
        return next(self.scalar_results)

    def add(self, instance: object) -> None:
        self.added.append(instance)

    async def commit(self) -> None:
        self.commits += 1

    async def refresh(self, instance: object) -> None:
        instance.id = instance.id or uuid4()
        instance.created_at = instance.created_at or datetime.now(timezone.utc)


def make_request(secret: str = "unit-test-signing-secret-that-is-long-enough") -> SimpleNamespace:
    return SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(
                jwt_secret_key=secret,
                jwt_access_token_expire_minutes=60,
            )
        )
    )


def test_password_hashes_are_salted_and_verified() -> None:
    first_hash = hash_password("correct horse battery staple")
    second_hash = hash_password("correct horse battery staple")

    assert first_hash != second_hash
    assert verify_password("correct horse battery staple", first_hash)
    assert not verify_password("wrong password", first_hash)


def test_auth_openapi_matches_local_signup_login_contract() -> None:
    schema = app.openapi()
    signup_operation = schema["paths"]["/auth/signup"]["post"]
    login_operation = schema["paths"]["/auth/login"]["post"]

    assert "security" not in signup_operation
    assert "security" not in login_operation
    signup_response_ref = signup_operation["responses"]["201"]["content"][
        "application/json"
    ]["schema"]["$ref"]
    assert signup_response_ref.endswith("/AuthResponse")
    auth_response = schema["components"]["schemas"]["AuthResponse"]
    assert set(auth_response["properties"]) == {"token", "user"}


def test_signup_rejects_passwords_over_bcrypt_byte_limit() -> None:
    with pytest.raises(ValidationError):
        SignupRequest(
            email="ada@example.com",
            password="é" * 37,
            role="student",
            full_name="Ada Lovelace",
        )


@pytest.mark.asyncio
async def test_signup_creates_local_account_and_returns_bearer_token() -> None:
    session = FakeSession([None])

    result = await signup(
        SignupRequest(
            email=" ADA@Example.com ",
            password="correct horse battery staple",
            role="student",
            full_name=" Ada Lovelace ",
        ),
        request=make_request(),  # type: ignore[arg-type]
        session=session,  # type: ignore[arg-type]
    )

    user = session.added[0]
    assert user.email == "ada@example.com"
    assert user.full_name == "Ada Lovelace"
    assert user.password_hash != "correct horse battery staple"
    assert verify_password("correct horse battery staple", user.password_hash)
    assert result.token
    assert result.user.id == user.id
    assert session.commits == 1


@pytest.mark.asyncio
async def test_signup_rejects_duplicate_email() -> None:
    session = FakeSession([object()])

    with pytest.raises(HTTPException) as error:
        await signup(
            SignupRequest(
                email="ada@example.com",
                password="correct horse battery staple",
                role="student",
                full_name="Ada Lovelace",
            ),
            request=make_request(),  # type: ignore[arg-type]
            session=session,  # type: ignore[arg-type]
        )

    assert error.value.status_code == 409
    assert session.commits == 0


@pytest.mark.asyncio
async def test_login_validates_password_and_returns_user_token() -> None:
    from app.routes.auth import login

    from app.models import User

    user = User(
        id=uuid4(),
        email="ada@example.com",
        full_name="Ada Lovelace",
        password_hash=hash_password("correct horse battery staple"),
        role="student",
    )
    result = await login(
        LoginRequest(email=" ADA@example.com ", password="correct horse battery staple"),
        request=make_request(),  # type: ignore[arg-type]
        session=FakeSession([user]),  # type: ignore[arg-type]
    )

    assert result.user.id == user.id
    assert result.token


@pytest.mark.asyncio
async def test_login_rejects_incorrect_password() -> None:
    from app.routes.auth import login

    from app.models import User

    user = User(
        id=uuid4(),
        email="ada@example.com",
        full_name="Ada Lovelace",
        password_hash=hash_password("correct horse battery staple"),
        role="student",
    )

    with pytest.raises(HTTPException) as error:
        await login(
            LoginRequest(email="ada@example.com", password="incorrect password"),
            request=make_request(),  # type: ignore[arg-type]
            session=FakeSession([user]),  # type: ignore[arg-type]
        )

    assert error.value.status_code == 401


@pytest.mark.asyncio
async def test_local_access_token_is_accepted_and_invalid_signature_rejected() -> None:
    user_id = uuid4()
    secret = "unit-test-signing-secret-that-is-long-enough"
    token = create_access_token(
        user_id,
        "ada@example.com",
        "student",
        secret,
        expires_in_minutes=60,
    )
    request = make_request(secret)
    credentials = SimpleNamespace(credentials=token)

    claims = await get_current_claims(request, credentials)  # type: ignore[arg-type]

    assert claims["sub"] == str(user_id)
    assert claims["email"] == "ada@example.com"
    assert claims["role"] == "student"
    request.app.state.jwt_secret_key = "a-different-signing-secret-that-is-long-enough"
    with pytest.raises(HTTPException) as error:
        await get_current_claims(request, credentials)  # type: ignore[arg-type]

    assert error.value.status_code == 401