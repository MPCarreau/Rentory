from datetime import date
from pathlib import Path

from fastapi import FastAPI, HTTPException, Security, Header
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app import auth, repository, service
from app.database import connect
import json


# Initialize the FastAPI application.
app = FastAPI(
    title="Rentory",
    version="0.3.0",
    description="Authentication and concurrency-safe, idempotent rental bookings"
)

# Locate the root directory of the project.
BASE_DIR = Path(__file__).resolve().parent.parent

# Use the published OpenAPI contract instead of
# FastAPI's automatically generated contract.
def custom_openapi():

    # Return the cached contract if already loaded.
    if app.openapi_schema is not None:
        return app.openapi_schema

    # Load the machine-readable API contract.
    contract_path = BASE_DIR / "openapi.json"

    with contract_path.open(encoding="utf-8") as file:
        app.openapi_schema = json.load(file)

    return app.openapi_schema


# Configure FastAPI to use our published contract.
app.openapi = custom_openapi

# Serve static frontend files, including HTML, CSS and JavaScript.
app.mount(
    "/frontend",
    StaticFiles(directory=BASE_DIR / "frontend"),
    name="frontend"
)


# --------------------------------------------------
# Request and response schemas
# --------------------------------------------------

# Defines the expected login request body.
class LoginRequest(BaseModel):
    email: str
    password: str


# Defines the expected reservation request body.
# Pydantic validates the field types before processing.
class ReservationRequest(BaseModel):
    item_id: int
    start_date: date
    end_date: date


# Defines the public structure of a reservation response.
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

    # Verify that the application can communicate with PostgreSQL.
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

    # Generate a signed JWT for authenticated requests.
    return {
        "access_token": auth.issue_token(user),
        "token_type": "bearer"
    }


# --------------------------------------------------
# Equipment catalogue
# --------------------------------------------------

@app.get("/items")
def items():

    # Retrieve the equipment catalogue from the database.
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

    # Extract the idempotency key from the HTTP header.
    # None allows the domain layer to handle missing keys
    # using our documented application error code.
    idempotency_key: str | None = Header(
        default=None,
        alias="Idempotency-Key"
    ),

    # Authenticate the caller and require write permission.
    user=Security(
        auth.current_user,
        scopes=["reservations:write"]
    )
):
    try:

        # Open a database connection and transaction.
        # The context manager commits on success and
        # rolls back if an exception occurs.
        with connect() as conn:

            # Delegate the reservation workflow to the service layer.
            # The service coordinates domain validation, idempotency,
            # pessimistic locking and database operations.
            #
            # The user ID comes from the authenticated JWT,
            # rather than from the client's request body.
            return service.reserve(
                conn,
                user["id"],
                body.item_id,
                body.start_date,
                body.end_date,
                idempotency_key
            )

    # Translate service exceptions into HTTP responses.
    # These handlers remain outside the connection context
    # so failed operations trigger a transaction rollback.

    except service.ItemNotFound:

        # The requested equipment does not exist.
        raise HTTPException(
            status_code=404,
            detail="item_not_found"
        )

    except service.ItemUnavailable:

        # The equipment is already reserved during
        # the requested rental period.
        raise HTTPException(
            status_code=409,
            detail="item_unavailable"
        )

    except service.IdempotencyKeyReuse:

        # The client reused an existing idempotency key
        # with different reservation parameters.
        raise HTTPException(
            status_code=422,
            detail="idempotency_key_reuse"
        )

    except ValueError as exc:

        # Translate domain validation failures into
        # client-readable HTTP error responses.
        if str(exc) == "Idempotency key is required":
            detail = "idempotency_key_required"

        elif str(exc) == "Invalid idempotency key":
            detail = "invalid_idempotency_key"

        else:

            # Preserve other validation errors,
            # including invalid rental dates.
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

    # Authenticate the caller and require read permission.
    user=Security(
        auth.current_user,
        scopes=["reservations:read"]
    )
):

    # Retrieve only reservations belonging to the
    # authenticated user, preventing access to other
    # users' reservation records through this endpoint.
    with connect() as conn:
        return repository.user_reservations(
            conn, user["id"]
        )


# --------------------------------------------------
# Frontend
# --------------------------------------------------

# Serve the frontend without including this route
# in the automatically generated OpenAPI schema.
@app.get("/demo", include_in_schema=False)
def demo_frontend():
    return FileResponse(
        BASE_DIR / "frontend" / "index.html"
    )