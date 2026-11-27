from datetime import date
from pathlib import Path
import json

from fastapi import FastAPI, HTTPException, Security, Header
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from app import auth, repository, service
from app.database import connect

import uuid
from fastapi import Request
from app.logging_config import configure_logging
import psycopg


# Initialize the FastAPI application.
app = FastAPI(
    title="Rentory",
    version="0.4.0",
    description="Authentication and concurrency-safe, idempotent rental bookings"
)

# Initialize the structured application logger.
logger = configure_logging()


@app.middleware("http")
async def correlation_middleware(request: Request, call_next):
    """Associate incoming HTTP requests with a correlation identifier."""

    # Generate a unique identifier for the incoming request.
    correlation_id = str(uuid.uuid4())

    # Make the identifier available throughout the request.
    request.state.correlation_id = correlation_id

    # Associate related log entries with the same identifier.
    log_context = {"correlation_id": correlation_id}

    logger.info(
        "Request received: " + request.method,
        extra=log_context
    )

    try:
        # Pass the request to the appropriate API endpoint.
        response = await call_next(request)

    except Exception:
        # Record unexpected failures without logging sensitive details.
        logger.error(
            "Request failed unexpectedly",
            extra=log_context
        )
        raise

    # Return the correlation identifier to the client.
    response.headers["X-Correlation-ID"] = correlation_id

    # Record the outcome using the same correlation identifier.
    logger.info(
        f"Request completed: HTTP {response.status_code}",
        extra=log_context
    )

    return response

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
    """Define the data required to create a reservation."""

    item_id: int
    start_date: date
    end_date: date

    # Optional rental instructions, limited to 500 characters.
    # Existing clients can omit this field.
    notes: str | None = Field(default=None, max_length=500)


class ReservationResponse(BaseModel):
    """Define the data returned for a reservation."""

    id: int
    user_id: int
    item_id: int
    start_date: date
    end_date: date
    status: str

    # Allow older reservations and stored idempotency
    # responses to omit the notes field.
    notes: str | None = Field(default=None, max_length=500)


# --------------------------------------------------
# Health endpoint
# --------------------------------------------------

@app.get("/health")
def health():

    # Verify connectivity to PostgreSQL.
    with connect() as conn:
        conn.execute("SELECT 1")

    return {"status": "ok"}

@app.get("/health/live")
def liveness():
    """Determine whether the application is running."""

    # Confirm that the application can respond to HTTP requests.
    # Do not check external dependencies.
    return {"status": "alive"}

@app.get("/health/ready")
def readiness():
    """Determine whether the application is ready to serve requests."""

    try:
        # Verify that PostgreSQL is reachable and responsive.
        with connect() as conn:
            conn.execute("SELECT 1")

        # The application and its database are available.
        return {"status": "ready"}

    except psycopg.Error:
        # Return HTTP 503 when the database is unavailable.
        # Do not expose internal database errors to the caller.
        return JSONResponse(
            status_code=503,
            content={"status": "not_ready"}
        )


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
    response_model=ReservationResponse,
    response_model_exclude_none=True
)
def reserve(
    body: ReservationRequest,
    idempotency_key: str | None = Header(
        default=None,
        alias="Idempotency-Key"
    ),
    user=Security(
        auth.current_user,
        scopes=["reservations:write"]
    )
):
    """Create a reservation for the authenticated user."""

    try:
        # Open a database transaction and delegate
        # reservation creation to the service layer.
        with connect() as conn:
            return service.reserve(
                conn,
                user,
                body.item_id,
                body.start_date,
                body.end_date,
                idempotency_key,
                body.notes
            )

    # Translate service exceptions into appropriate HTTP errors.
    except service.InsufficientScope:
        raise HTTPException(
            status_code=403,
            detail="insufficient_scope"
        )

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

    # Translate domain validation errors into HTTP 422 responses.
    except ValueError as exc:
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
    response_model=list[ReservationResponse],
    response_model_exclude_none=True
)
def my_reservations(
    user=Security(
        auth.current_user,
        scopes=["reservations:read"]
    )
):
    """Retrieve reservations belonging to the authenticated user."""

    try:
        # Delegate retrieval and authorization
        # to the service layer.
        with connect() as conn:
            return service.my_reservations(conn, user)

    # Reject users without reservation read permissions.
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