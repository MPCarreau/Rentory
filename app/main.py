"""Rentory HTTP interface and application configuration."""

from datetime import date
from pathlib import Path
import json
import uuid

import psycopg

from fastapi import (
    FastAPI,
    HTTPException,
    Security,
    Header,
    Request
)
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field, ConfigDict, model_validator

from app import auth, repository, service
from app.database import connect
from app.logging_config import configure_logging


# --------------------------------------------------
# Application configuration
# --------------------------------------------------

app = FastAPI(
    title="Rentory",
    version="0.6.0",
    description="Multi-tenant rental inventory and reservation platform",
    debug=False
)

logger = configure_logging()

BASE_DIR = Path(__file__).resolve().parent.parent


# --------------------------------------------------
# Structured logging and correlation identifiers
# --------------------------------------------------

@app.middleware("http")
async def correlation_middleware(request: Request, call_next):
    """Associate incoming requests with a correlation identifier."""

    correlation_id = str(uuid.uuid4())

    request.state.correlation_id = correlation_id

    log_context = {"correlation_id": correlation_id}

    logger.info(
        "Request received: " + request.method,
        extra=log_context
    )

    try:
        response = await call_next(request)

    except Exception:
        logger.error(
            "Request failed unexpectedly",
            extra=log_context
        )
        raise

    response.headers["X-Correlation-ID"] = correlation_id

    logger.info(
        f"Request completed: HTTP {response.status_code}",
        extra=log_context
    )

    return response


# --------------------------------------------------
# OpenAPI contract
# --------------------------------------------------

def custom_openapi():
    """Load the published API contract."""

    if app.openapi_schema is not None:
        return app.openapi_schema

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
# Authentication and registration schemas
# --------------------------------------------------

class LoginRequest(BaseModel):
    email: str
    password: str


class CustomerRegistration(BaseModel):
    email: str
    password: str = Field(min_length=8, max_length=72)


class CompanyRegistration(BaseModel):
    name: str = Field(min_length=1, max_length=150)
    email: str
    password: str = Field(min_length=8, max_length=72)


class AccountResponse(BaseModel):
    id: int
    email: str
    role: str
    company_id: int | None = None


class CompanyResponse(BaseModel):
    id: int
    name: str


class CompanyRegistrationResponse(BaseModel):
    company: CompanyResponse
    administrator: AccountResponse


# --------------------------------------------------
# Inventory schemas
# --------------------------------------------------

class ItemCreate(BaseModel):
    name: str = Field(min_length=1, max_length=150)


class ItemUpdate(BaseModel):

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(
        default=None,
        min_length=1,
        max_length=150
    )

    active: bool | None = Field(
        default=None,
        strict=True
    )

    @model_validator(mode="after")
    def validate_update(self):

        if not self.model_fields_set:
            raise ValueError("empty_item_update")

        for field in self.model_fields_set:
            if getattr(self, field) is None:
                raise ValueError("null_item_update")

        return self


class ItemResponse(BaseModel):
    id: int
    name: str
    company_id: int
    active: bool

class ReservedPeriod(BaseModel):
    """A confirmed rental period."""

    start_date: date
    end_date: date


class AvailabilityResponse(BaseModel):
    """Public availability information for an equipment item."""

    item_id: int
    reserved_periods: list[ReservedPeriod]   


# --------------------------------------------------
# Reservation schemas
# --------------------------------------------------

class ReservationRequest(BaseModel):
    """Define the data required to create a reservation."""

    item_id: int
    start_date: date
    end_date: date

    notes: str | None = Field(
        default=None,
        max_length=500
    )


class ReservationResponse(BaseModel):
    """Define the data returned for a reservation."""

    id: int
    user_id: int
    item_id: int
    start_date: date
    end_date: date
    status: str

    notes: str | None = Field(
        default=None,
        max_length=500
    )


# --------------------------------------------------
# Health endpoints
# --------------------------------------------------

@app.get("/health")
def health():
    """Verify database connectivity."""

    with connect() as conn:
        conn.execute("SELECT 1")

    return {"status": "ok"}


@app.get("/health/live")
def liveness():
    """Determine whether the application is running."""

    return {"status": "alive"}


@app.get("/health/ready")
def readiness():
    """Determine whether the application is ready."""

    try:

        with connect() as conn:
            conn.execute("SELECT 1")

        return {"status": "ready"}

    except psycopg.Error:

        return JSONResponse(
            status_code=503,
            content={"status": "not_ready"}
        )


# --------------------------------------------------
# Authentication
# --------------------------------------------------

@app.post("/auth/login")
def login(body: LoginRequest):
    """Authenticate a customer or company administrator."""

    # Normalize email addresses consistently with registration.
    email = body.email.strip().lower()

    with connect() as conn:

        user = repository.find_user_by_email(
            conn,
            email
        )

        # Preserve access to older accounts whose stored
        # email addresses may not have been normalized.
        if user is None and email != body.email:
            user = repository.find_user_by_email(
                conn,
                body.email
            )

    if not user or not auth.verify_password(
        body.password,
        user["password_hash"]
    ):
        raise HTTPException(
            status_code=401,
            detail="invalid_credentials"
        )

    # Preserve the existing login response structure.
    return {
        "access_token": auth.issue_token(user),
        "token_type": "bearer"
    }


# --------------------------------------------------
# Customer registration
# --------------------------------------------------

@app.post(
    "/auth/register",
    status_code=201,
    response_model=AccountResponse
)
def register_customer(body: CustomerRegistration):
    """Create a new customer account."""

    try:

        with connect() as conn:

            return service.register_customer(
                conn,
                body.email,
                body.password
            )

    except service.EmailAlreadyRegistered:

        raise HTTPException(
            status_code=409,
            detail="email_already_registered"
        )

    except ValueError as exc:

        raise HTTPException(
            status_code=422,
            detail=str(exc)
        )


# --------------------------------------------------
# Company registration
# --------------------------------------------------

@app.post(
    "/companies",
    status_code=201,
    response_model=CompanyRegistrationResponse
)
def register_company(body: CompanyRegistration):
    """Register a company and its administrator."""

    try:

        # Company and administrator creation occur
        # within the same database transaction.
        with connect() as conn:

            return service.register_company(
                conn,
                body.name,
                body.email,
                body.password
            )

    except service.EmailAlreadyRegistered:

        # The transaction is rolled back before
        # returning the HTTP error.
        raise HTTPException(
            status_code=409,
            detail="email_already_registered"
        )

    except ValueError as exc:

        raise HTTPException(
            status_code=422,
            detail=str(exc)
        )


# --------------------------------------------------
# Public company catalogue
# --------------------------------------------------

@app.get(
    "/companies",
    response_model=list[CompanyResponse]
)
def companies():
    """Retrieve all registered rental companies."""

    with connect() as conn:
        return service.get_companies(conn)


# --------------------------------------------------
# Administrator inventory
# --------------------------------------------------

@app.get(
    "/companies/me/items",
    response_model=list[ItemResponse]
)
def admin_items(
    user=Security(
        auth.current_user,
        scopes=["inventory:read"]
    )
):
    """Retrieve all inventory owned by the administrator."""

    try:

        with connect() as conn:

            return service.get_admin_items(
                conn,
                user
            )

    except service.InsufficientScope:

        raise HTTPException(
            status_code=403,
            detail="insufficient_scope"
        )


# --------------------------------------------------
# Administrator reservations
# --------------------------------------------------

@app.get(
    "/companies/me/reservations",
    response_model=list[ReservationResponse],
    response_model_exclude_none=True
)
def company_reservations(
    user=Security(
        auth.current_user,
        scopes=["company:reservations:read"]
    )
):
    """Retrieve reservations belonging to the company."""

    try:

        with connect() as conn:

            return service.get_company_reservations(
                conn,
                user
            )

    except service.InsufficientScope:

        raise HTTPException(
            status_code=403,
            detail="insufficient_scope"
        )


# --------------------------------------------------
# Public company inventory
# --------------------------------------------------

@app.get(
    "/companies/{company_id}/items",
    response_model=list[ItemResponse]
)
def company_items(company_id: int):
    """Retrieve a company's active rental inventory."""

    try:

        with connect() as conn:

            return service.get_company_items(
                conn,
                company_id
            )

    except service.CompanyNotFound:

        raise HTTPException(
            status_code=404,
            detail="company_not_found"
        )


# --------------------------------------------------
# Existing public equipment catalogue
# --------------------------------------------------

@app.get("/items")
def items():
    """Retrieve active equipment across all companies."""

    # Preserve the original endpoint for existing clients.
    with connect() as conn:
        return repository.list_items(conn)


@app.get(
    "/items/{item_id}/availability",
    response_model=AvailabilityResponse
)
def get_item_availability(item_id: int):
    """
    Retrieve confirmed rental periods for active equipment.

    This public endpoint does not expose customer identities,
    reservation identifiers or private rental notes.
    """

    try:
        with connect() as conn:
            return service.get_item_availability(
                conn,
                item_id
            )

    except service.ItemNotFound:
        raise HTTPException(
            status_code=404,
            detail="item_not_found"
        )


# --------------------------------------------------
# Inventory creation
# --------------------------------------------------

@app.post(
    "/items",
    status_code=201,
    response_model=ItemResponse
)
def add_item(
    body: ItemCreate,
    user=Security(
        auth.current_user,
        scopes=["inventory:write"]
    )
):
    """Add equipment to the administrator's company."""

    try:

        with connect() as conn:

            return service.add_item(
                conn,
                user,
                body.name
            )

    except service.InsufficientScope:

        raise HTTPException(
            status_code=403,
            detail="insufficient_scope"
        )

    except ValueError as exc:

        raise HTTPException(
            status_code=422,
            detail=str(exc)
        )


# --------------------------------------------------
# Inventory modification
# --------------------------------------------------

@app.patch(
    "/items/{item_id}",
    response_model=ItemResponse
)
def edit_item(
    item_id: int,
    body: ItemUpdate,
    user=Security(
        auth.current_user,
        scopes=["inventory:write"]
    )
):
    """Modify or deactivate company-owned equipment."""

    try:

        with connect() as conn:

            return service.edit_item(
                conn,
                user,
                item_id,
                body.name,
                body.active
            )

    except service.InsufficientScope:

        raise HTTPException(
            status_code=403,
            detail="insufficient_scope"
        )

    except service.ItemNotFound:

        # Do not reveal whether equipment belongs
        # to another company.
        raise HTTPException(
            status_code=404,
            detail="item_not_found"
        )

    except ValueError as exc:

        raise HTTPException(
            status_code=422,
            detail=str(exc)
        )



@app.get(
    "/items/{item_id}/availability",
    response_model=AvailabilityResponse
)
def get_item_availability(item_id: int):
    """
    Retrieve confirmed rental periods for active equipment.

    This public endpoint does not expose customer identities,
    reservation identifiers or private rental notes.
    """

    try:
        with connect() as conn:
            return service.get_item_availability(
                conn,
                item_id
            )

    except service.ItemNotFound:
        raise HTTPException(
            status_code=404,
            detail="item_not_found"
        )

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
    """Create a concurrency-safe and idempotent reservation."""

    try:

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
# Personal reservations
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
    """Retrieve reservations belonging to the customer."""

    try:

        with connect() as conn:

            return service.my_reservations(
                conn,
                user
            )

    except service.InsufficientScope:

        raise HTTPException(
            status_code=403,
            detail="insufficient_scope"
        )


# --------------------------------------------------
# Reservation cancellation
# --------------------------------------------------

@app.delete(
    "/reservations/{reservation_id}",
    response_model=ReservationResponse,
    response_model_exclude_none=True
)
def cancel_reservation(
    reservation_id: int,
    user=Security(
        auth.current_user,
        scopes=["reservations:write"]
    )
):
    """Cancel a reservation belonging to the customer."""

    try:

        with connect() as conn:

            return service.cancel_reservation(
                conn,
                user,
                reservation_id
            )

    except service.InsufficientScope:

        raise HTTPException(
            status_code=403,
            detail="insufficient_scope"
        )

    except service.ReservationNotFound:

        raise HTTPException(
            status_code=404,
            detail="reservation_not_found"
        )

    except service.ItemNotFound:

        raise HTTPException(
            status_code=404,
            detail="item_not_found"
        )

    except service.CancellationNotAllowed:

        raise HTTPException(
            status_code=409,
            detail="cancellation_not_allowed"
        )


# --------------------------------------------------
# Frontend
# --------------------------------------------------

@app.get("/demo", include_in_schema=False)
def demo_frontend():
    """Serve the customer-facing frontend."""

    return FileResponse(
        BASE_DIR / "frontend" / "index.html"
    )

@app.get("/admin", include_in_schema=False)
def admin_dashboard():
    return FileResponse("frontend/admin.html")