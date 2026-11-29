"""Authentication and account authorization using RS256 JWTs."""
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import bcrypt
import jwt

from dotenv import load_dotenv
from fastapi import Depends, HTTPException
from fastapi.security import (
    HTTPAuthorizationCredentials,
    HTTPBearer,
    SecurityScopes
)

from app import repository
from app.database import connect


load_dotenv()

logger = logging.getLogger("rentory")

bearer = HTTPBearer(auto_error=False)


# --------------------------------------------------
# Password verification
# --------------------------------------------------

def verify_password(password: str, hashed: str) -> bool:
    """Verify a supplied password against its stored bcrypt hash."""

    try:
        return bcrypt.checkpw(
            password.encode("utf-8"),
            hashed.encode("utf-8")
        )

    except ValueError:
        # Reject invalid passwords without exposing
        # internal authentication errors.
        return False


# --------------------------------------------------
# Token generation
# --------------------------------------------------

def issue_token(user: dict) -> str:
    """Issue a signed JWT for an authenticated account."""

    now = datetime.now(timezone.utc)

    claims = {
        "sub": str(user["id"]),
        "scope": user["scopes"],
        "role": user["role"],
        "company_id": user["company_id"],
        "iss": os.getenv("JWT_ISSUER", "rentory-local"),
        "aud": os.getenv("JWT_AUDIENCE", "rentory-api"),
        "iat": now,
        "nbf": now,
        "exp": now + timedelta(
            minutes=int(os.getenv("TOKEN_MINUTES", "15"))
        )
    }

    # Load the private key used to sign tokens.
    private_key = Path(
        os.getenv(
            "JWT_PRIVATE_KEY_FILE",
            "keys/private.pem"
        )
    ).read_text()

    return jwt.encode(
        claims,
        private_key,
        algorithm="RS256"
    )


# --------------------------------------------------
# Token verification and authorization
# --------------------------------------------------

def current_user(
    security_scopes: SecurityScopes,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
):
    """Authenticate the request and verify current account permissions."""

    # Reject requests without an authentication token.
    if credentials is None:
        raise HTTPException(
            status_code=401,
            detail="missing_token",
            headers={"WWW-Authenticate": "Bearer"}
        )

    try:

        # Load the public key used to verify tokens.
        public_key = Path(
            os.getenv(
                "JWT_PUBLIC_KEY_FILE",
                "keys/public.pem"
            )
        ).read_text()

        # Verify the token signature and required claims.
        payload = jwt.decode(
            credentials.credentials,
            public_key,
            algorithms=["RS256"],
            issuer=os.getenv("JWT_ISSUER", "rentory-local"),
            audience=os.getenv("JWT_AUDIENCE", "rentory-api"),
            options={
                "require": [
                    "sub",
                    "iss",
                    "aud",
                    "exp",
                    "iat",
                    "nbf"
                ]
            }
        )

        user_id = int(payload["sub"])

    except (jwt.PyJWTError, ValueError, TypeError, OSError) as exc:

        # Record the rejection category without exposing
        # credentials, tokens or cryptographic keys.
        logger.warning(
            "JWT validation rejected: %s",
            type(exc).__name__
        )

        raise HTTPException(
            status_code=401,
            detail="invalid_token",
            headers={"WWW-Authenticate": "Bearer"}
        )

    # Retrieve the current account from PostgreSQL.
    #
    # Do not rely exclusively on token claims because
    # account permissions or company affiliation may
    # have changed since the token was issued.
    with connect() as conn:

        user = repository.find_user_by_id(
            conn,
            user_id
        )

    # Reject tokens belonging to accounts that no longer exist.
    if user is None:
        logger.warning("JWT rejected: account no longer exists")
        raise HTTPException(
            status_code=401,
            detail="invalid_token",
            headers={"WWW-Authenticate": "Bearer"}
        )

    # Retrieve the permissions granted by the original token.
    token_scopes = set(
        payload.get("scope", "").split()
    )

    # Retrieve the account's current database permissions.
    account_scopes = set(
        user["scopes"].split()
    )

    # Only grant permissions present in both the token
    # and the current account configuration.
    granted = token_scopes.intersection(account_scopes)

    # Verify that all permissions required by the endpoint
    # have been granted to the authenticated account.
    required = set(security_scopes.scopes)

    if not required.issubset(granted):
        raise HTTPException(
            status_code=403,
            detail="insufficient_scope"
        )

    # Provide verified account information to the service layer.
    return {
        "id": user["id"],
        "scopes": granted,
        "role": user["role"],
        "company_id": user["company_id"]
    }