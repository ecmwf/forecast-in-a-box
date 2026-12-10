# (C) Copyright 2024- ECMWF.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
#
# In applying this licence, ECMWF does not waive the privileges and immunities
# granted to it by virtue of its status as an intergovernmental organisation
# nor does it submit to any jurisdiction.

import logging
from collections.abc import AsyncGenerator

import jwt
import pydantic
from fastapi import Depends, HTTPException, Request, responses
from fastapi_users import BaseUserManager, FastAPIUsers, UUIDIDMixin, schemas
from fastapi_users.authentication import AuthenticationBackend, CookieTransport, JWTStrategy
from fastapi_users.db import SQLAlchemyUserDatabase
from fastapi_users.exceptions import InvalidPasswordException
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from forecastbox.schemata.user import OAuthAccount, UserTable, async_session_maker
from forecastbox.utility.auth import PASSTHROUGH_USER_ID, AuthContext, UserId
from forecastbox.utility.config import config

SECRET = config.auth.jwt_secret.get_secret_value()
COOKIE_NAME = "forecastbox_auth"

logger = logging.getLogger(__name__)


class UserRead(schemas.BaseUser[pydantic.UUID4]):
    pass


class UserCreate(schemas.BaseUserCreate):
    pass


class UserUpdate(schemas.BaseUserUpdate):
    pass


# ** DB part **


async def get_async_session() -> AsyncGenerator[AsyncSession, None]:
    async with async_session_maker() as session:
        yield session


async def get_user_db(
    session: AsyncSession = Depends(get_async_session),
) -> AsyncGenerator[SQLAlchemyUserDatabase[UserTable, pydantic.UUID4], None]:
    yield SQLAlchemyUserDatabase(session, UserTable, OAuthAccount)


# ** util part **


def verify_entitlements(user: UserTable) -> bool:
    if not hasattr(user, "oauth_accounts") or not user.oauth_accounts:
        return True

    if config.auth.oidc is None or config.auth.oidc.required_roles is None:
        logger.warning("Entitlements are not configured, skipping verification.")
        return True

    for account in user.oauth_accounts:
        if account.access_token is None:
            continue
        try:
            # Decode the JWT without verifying the signature to check the scope
            access_info = jwt.decode(account.access_token, options={"verify_signature": False})
            for entitlement in config.auth.oidc.required_roles:
                if entitlement in access_info.get("entitlements", []):
                    return True
        except jwt.PyJWTError as e:
            logger.error(f"Failed to decode JWT for user {user.id}: {e}")

    return False


class UserManager(UUIDIDMixin, BaseUserManager[UserTable, pydantic.UUID4]):
    reset_password_token_secret = SECRET
    verification_token_secret = SECRET

    async def on_after_register(self, user: UserTable, request: Request | None = None) -> None:
        async with async_session_maker() as session:
            query = select(func.count("*")).select_from(UserTable)
            user_count = (await session.execute(query)).scalar()
            if user_count == 1:
                query = update(UserTable).where(UserTable.id == user.id).values(is_superuser=True)  # ty: ignore[invalid-argument-type] # db
                _ = await session.execute(query)
                await session.commit()

    async def on_after_login(self, user: UserTable, request: Request | None = None, response: responses.Response | None = None) -> None:
        if not verify_entitlements(user):
            logger.error(f"User {user.id} does not have the required entitlements.")
            raise HTTPException(status_code=403, detail="You do not have the required entitlements to access this resource.")

        if response is not None:
            response.status_code = 302
            response.headers["location"] = "/"

    async def on_after_forgot_password(self, user: UserTable, token: str, request: Request | None = None) -> None:
        logger.error(f"User {user.id} has forgot their password. Reset token: {token}")

    async def on_after_request_verify(self, user: UserTable, token: str, request: Request | None = None) -> None:
        logger.error(f"Verification requested for user {user.id}. Verification token: {token}")

    # TODO this is a hack, we validate email in this method. Consider a PR to the fastapi_users
    async def validate_password(self, password: str, user: UserCreate | UserRead) -> None:  # ty: ignore[incompatible-method-override]
        if config.auth.domain_allowlist_registry:
            domain = user.email.split("@")[1]
            if domain not in config.auth.domain_allowlist_registry:
                raise InvalidPasswordException(reason=f"Domain '{domain}' is not allowed.")


async def get_user_manager(user_db: SQLAlchemyUserDatabase = Depends(get_user_db)) -> AsyncGenerator[UserManager, None]:
    yield UserManager(user_db)


# bearer_transport = BearerTransport(tokenUrl="/api/v1/auth/jwt/login")
cookie_transport = CookieTransport(cookie_name=COOKIE_NAME)


def get_jwt_strategy() -> JWTStrategy:
    return JWTStrategy(secret=SECRET, lifetime_seconds=24 * 60 * 60)


auth_backend = AuthenticationBackend(
    name="jwt",
    transport=cookie_transport,
    get_strategy=get_jwt_strategy,
)

fastapi_users = FastAPIUsers[UserTable, pydantic.UUID4](get_user_manager, [auth_backend])

current_active_user = fastapi_users.current_user(active=True, optional=config.auth.passthrough)


async def get_auth_context(user: UserRead | None = Depends(current_active_user)) -> AuthContext:
    """Build an AuthContext from an optional authenticated user."""
    if user is None:
        if not config.auth.passthrough:
            raise ValueError("Unauthenticated request in non-passthrough deployment")
        return AuthContext(user_id=PASSTHROUGH_USER_ID, is_admin=True)
    else:
        return AuthContext(user_id=UserId(str(user.id)), is_admin=user.is_superuser)


def get_admin_user(user: UserRead | None = Depends(current_active_user)) -> UserRead | None:
    """Dependency requiring an admin user; in passthrough deployments any (possibly absent) user is accepted."""
    if config.auth.passthrough:
        return user
    if user is None or not user.is_superuser:
        raise HTTPException(status_code=403, detail="Not an admin user")
    return user
