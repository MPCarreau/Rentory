from datetime import date
from pathlib import Path
import json

from fastapi import FastAPI, HTTPException, Security, Header
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app import auth, repository, service
from app.database import connect


# Initialize the FastAPI application.
app = FastAPI(
    title="Rentory",
    version="0.3.0",
    description="Authentication and concurrency-safe, idempotent rental bookings"
)

# Locate the root directory of the project.
BASE_DIR = Path(__file__).resolve().parent.parent


# --------------------------------------------------
# OpenAPI contract
# --------------------------------------------------

def custom_openapi():

    # Return the cached contract if already loaded.
    if app.openapi_schema is not None:
        return app.openapi_schema

    # Load the published machine-readable contract.
    contract_path = BASE_DIR / "openapi.json"

    with contract_path.open(encoding="utf-8") as file:
        app.openapi_schema = json.load(file)

    return app.openapi_schema


app.openapi = custom_openapi


# Serve static frontend files.
app.mount(
    "/frontend",
    StaticFiles(directory=BASE_DIR / "frontend"),
    name="frontend"
)


# --------------------------------------------------
# Request and response schemas
# --------------------------------------------------

class LoginRequest(BaseModel):
    email: str
    password: str


class ReservationRequest(BaseModel):
    item_id: int
    start_date: date
    end_date: date


class ReservationResponse(BaseModel):
    id: int
    user_id: int
    item_id: int
    start_date: date
    end_date: date
    status: str


# --------------------------------------------------
# Health endpoint
# --------------------------------------------------

@app.get("/health")
def health():

    # Verify connectivity to PostgreSQL.
    with connect() as conn:
        conn.execute("SELECT 1")

    return {"status": "ok"}


# --------------------------------------------------
# Authentication
# --------------------------------------------------

@app.post("/auth/login")
def login(body: LoginRequest):

    # Retrieve the user through the repository layer.
    with connect() as conn:
        user = repository.find_user_by_email(conn, body.email)

    # Reject unknown users or incorrect passwords.
    if not user or not auth.verify_password(
        body.password, user["password_hash"]
    ):
        raise HTTPException(
            status_code=401,
            detail="invalid_credentials"
        )

    # Generate a signed JWT.
    return {
        "access_token": auth.issue_token(user),
        "token_type": "bearer"
    }


# --------------------------------------------------
# Equipment catalogue
# --------------------------------------------------

@app.get("/items")
def items():

    with connect() as conn:
        return repository.list_items(conn)


# --------------------------------------------------
# Reservation creation
# --------------------------------------------------

@app.post(
    "/reservations",
    status_code=201,
    response_model=ReservationResponse
)
def reserve(
    body: ReservationRequest,

    # Extract the idempotency key.
    idempotency_key: str | None = Header(
        default=None,
        alias="Idempotency-Key"
    ),

    # Authenticate the caller and require write permission
    # at the API layer.
    user=Security(
        auth.current_user,
        scopes=["reservations:write"]
    )
):
    try:

        # Open a database transaction.
        with connect() as conn:

            # Pass the complete authenticated identity.
            # The service independently verifies permissions
            # before executing the reservation workflow.
            return service.reserve(
                conn,
                user,
                body.item_id,
                body.start_date,
                body.end_date,
                idempotency_key
            )

    # Translate service-layer authorization failures.
    except service.InsufficientScope:

        raise HTTPException(
            status_code=403,
            detail="insufficient_scope"
        )

    # Translate business exceptions into HTTP responses.
    # Exceptions are handled outside the transaction
    # so unsuccessful operations trigger rollback.

    except service.ItemNotFound:

        raise HTTPException(
            status_code=404,
            detail="item_not_found"
        )

    except service.ItemUnavailable:

        raise HTTPException(
            status_code=409,
            detail="item_unavailable"
        )

    except service.IdempotencyKeyReuse:

        raise HTTPException(
            status_code=422,
            detail="idempotency_key_reuse"
        )

    except ValueError as exc:

        # Translate domain validation failures.
        if str(exc) == "Idempotency key is required":
            detail = "idempotency_key_required"

        elif str(exc) == "Invalid idempotency key":
            detail = "invalid_idempotency_key"

        else:
            detail = str(exc)

        raise HTTPException(
            status_code=422,
            detail=detail
        )


# --------------------------------------------------
# Retrieve personal reservations
# --------------------------------------------------

@app.get(
    "/reservations/me",
    response_model=list[ReservationResponse]
)
def my_reservations(

    # Authenticate the caller and require read permission
    # at the API layer.
    user=Security(
        auth.current_user,
        scopes=["reservations:read"]
    )
):
    try:

        with connect() as conn:

            # Delegate authorization and personal
            # reservation retrieval to the service layer.
            return service.my_reservations(
                conn, user
            )

    except service.InsufficientScope:

        raise HTTPException(
            status_code=403,
            detail="insufficient_scope"
        )


# --------------------------------------------------
# Frontend
# --------------------------------------------------

@app.get("/demo", include_in_schema=False)
def demo_frontend():

    return FileResponse(
        BASE_DIR / "frontend" / "index.html"
    )