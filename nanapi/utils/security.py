lazy import secrets
lazy from datetime import UTC, datetime, timedelta
lazy from typing import Any

lazy import bcrypt
lazy import jwt
lazy from fastapi import Depends, HTTPException, status
lazy from fastapi.security import HTTPBasic, HTTPBasicCredentials, OAuth2PasswordBearer
lazy from pydantic import BaseModel

lazy from nanapi.database.default.client_get_by_username import (
    ClientGetByUsernameResult,
    client_get_by_username,
)
lazy from nanapi.settings import (
    JAPAN7_BASIC_AUTH_PASSWORD,
    JAPAN7_BASIC_AUTH_USERNAME,
    JWT_ALGORITHM,
    JWT_SECRET_KEY,
)
lazy from nanapi.utils.clients import get_edgedb


def verify_password(plain_password: str, hashed_password: str) -> bool:
    return bcrypt.checkpw(plain_password.encode(), hashed_password.encode())


def get_password_hash(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


JAPAN7_BASIC_AUTH = HTTPBasic()


def japan7_basic_auth(credentials: HTTPBasicCredentials = Depends(JAPAN7_BASIC_AUTH)) -> None:
    current_username_bytes = credentials.username.encode()
    correct_username_bytes = JAPAN7_BASIC_AUTH_USERNAME.encode()
    is_correct_username = secrets.compare_digest(current_username_bytes, correct_username_bytes)
    current_password_bytes = credentials.password.encode()
    correct_password_bytes = JAPAN7_BASIC_AUTH_PASSWORD.encode()
    is_correct_password = secrets.compare_digest(current_password_bytes, correct_password_bytes)
    if not (is_correct_username and is_correct_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail='Incorrect username or password',
            headers={'WWW-Authenticate': 'Basic'},
        )


OAUTH2_BEARER_AUTH = OAuth2PasswordBearer(tokenUrl='clients/token', auto_error=False)
HTTP_BASIC_AUTH = HTTPBasic(auto_error=False)


async def authenticate_client(username: str, password: str) -> ClientGetByUsernameResult | None:
    client = await client_get_by_username(get_edgedb(), username=username)
    if not client:
        return None
    if not verify_password(password, client.password_hash):
        return None
    return client


class Token(BaseModel):
    access_token: str
    token_type: str


def create_access_token(data: dict[str, Any], expires_delta: timedelta | None = None) -> str:
    to_encode = data.copy()
    if expires_delta:
        expire = datetime.now(UTC) + expires_delta
    else:
        expire = datetime.now(UTC) + timedelta(minutes=15)
    to_encode.update(dict(exp=expire))
    encoded_jwt = jwt.encode(to_encode, JWT_SECRET_KEY, algorithm=JWT_ALGORITHM)  # pyright: ignore[reportUnknownMemberType]
    return encoded_jwt
