from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_claims
from app.database import get_session
from app.models import User
from app.schemas.auth import SignupRequest, UserResponse

router = APIRouter(prefix="/auth", tags=["auth"])


def _token_claim(claims: dict[str, Any], name: str, namespace: str) -> Any:
    return claims.get(name) or claims.get(f"{namespace}{name}")


@router.post(
    "/signup", response_model=UserResponse, status_code=status.HTTP_201_CREATED
)
async def signup(
    payload: SignupRequest,
    claims: dict[str, Any] = Depends(get_current_claims),
    session: AsyncSession = Depends(get_session),
) -> User:
    auth0_sub = claims["sub"]
    email = _token_claim(
        claims, "email", session.info.get("auth0_claims_namespace", "")
    )
    if not isinstance(email, str) or not email:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="The access token must include an email claim",
        )

    existing_user = await session.scalar(
        select(User).where((User.auth0_sub == auth0_sub) | (User.email == email))
    )
    if existing_user is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this identity or email already exists",
        )

    namespace = session.info.get("auth0_claims_namespace", "")
    avatar_url = _token_claim(claims, "picture", namespace)
    user = User(
        auth0_sub=auth0_sub,
        email=email,
        full_name=payload.full_name,
        avatar_url=avatar_url if isinstance(avatar_url, str) else None,
        role=payload.role,
    )
    session.add(user)
    try:
        await session.commit()
    except IntegrityError as error:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this identity or email already exists",
        ) from error
    await session.refresh(user)
    return user


@router.post("/login", response_model=UserResponse)
async def login(
    claims: dict[str, Any] = Depends(get_current_claims),
    session: AsyncSession = Depends(get_session),
) -> User:
    user = await session.scalar(select(User).where(User.auth0_sub == claims["sub"]))
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No profile found; complete signup first",
        )
    return user