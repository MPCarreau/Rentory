"""Use-case layer: authorization, multi-tenancy,
atomic reservations, idempotency and notifications."""

import bcrypt

from app import domain, repository


# --------------------------------------------------
# Service exceptions
# --------------------------------------------------

class ItemNotFound(Exception):
    pass


class ItemUnavailable(Exception):
    pass


class IdempotencyKeyReuse(Exception):
    pass


class InsufficientScope(Exception):
    pass


class EmailAlreadyRegistered(Exception):
    pass


class CompanyNotFound(Exception):
    pass


class ReservationNotFound(Exception):
    pass


class CancellationNotAllowed(Exception):
    pass


# --------------------------------------------------
# Authorization
# --------------------------------------------------

def require_scope(user, required_scope):
    """Enforce authorization within the service layer."""

    if required_scope not in user.get("scopes", set()):
        raise InsufficientScope()


def require_customer(user):
    """Restrict customer operations to customer accounts."""

    if user.get("role", "customer") != "customer":
        raise InsufficientScope()


def require_company_admin(user, required_scope):
    """Verify administrator permissions and company affiliation."""

    if user.get("role") != "company_admin":
        raise InsufficientScope()

    require_scope(user, required_scope)

    company_id = user.get("company_id")

    if company_id is None:
        raise InsufficientScope()

    return company_id


# --------------------------------------------------
# Account registration
# --------------------------------------------------

def register_customer(conn, email, password):
    """Register a new customer account."""

    email = domain.validate_email(email)
    domain.validate_password(password)

    # Hash the password before storing it.
    password_hash = bcrypt.hashpw(
        password.encode("utf-8"),
        bcrypt.gensalt()
    ).decode("utf-8")

    # Assign customer permissions on the server.
    # Clients cannot choose their own role or scopes.
    user = repository.create_user(
        conn,
        email,
        password_hash,
        "reservations:read reservations:write",
        role="customer",
        company_id=None
    )

    if user is None:
        raise EmailAlreadyRegistered()

    return user


def register_company(conn, name, email, password):
    """Register a company and its administrator atomically."""

    name = domain.validate_company_name(name)
    email = domain.validate_email(email)
    domain.validate_password(password)

    password_hash = bcrypt.hashpw(
        password.encode("utf-8"),
        bcrypt.gensalt()
    ).decode("utf-8")

    # Create the company.
    company = repository.create_company(conn, name)

    # Create its administrator within the same transaction.
    administrator = repository.create_user(
        conn,
        email,
        password_hash,
        "inventory:read inventory:write company:reservations:read",
        role="company_admin",
        company_id=company["id"]
    )

    # Raising an exception allows the caller to roll back
    # both company and account creation.
    if administrator is None:
        raise EmailAlreadyRegistered()

    return {
        "company": company,
        "administrator": administrator
    }


# --------------------------------------------------
# Public company and inventory operations
# --------------------------------------------------

def get_companies(conn):
    """Retrieve all registered rental companies."""

    return repository.list_companies(conn)


def get_company_items(conn, company_id):
    """Retrieve a company's active inventory."""

    if repository.find_company(conn, company_id) is None:
        raise CompanyNotFound()

    return repository.list_company_items(
        conn,
        company_id
    )


def get_item_availability(conn, item_id):
    """
    Retrieve public availability for an active equipment item.

    No authentication is required because only reserved
    date ranges are returned, without customer information.
    """

    availability = repository.get_item_availability(
        conn,
        item_id
    )

    # Missing or inactive equipment is not publicly available.
    if availability is None:
        raise ItemNotFound()

    return availability


# --------------------------------------------------
# Company administrator operations
# --------------------------------------------------

def get_admin_items(conn, user):
    """Retrieve all inventory owned by the administrator's company."""

    company_id = require_company_admin(
        user,
        "inventory:read"
    )

    return repository.list_admin_items(
        conn,
        company_id
    )


def add_item(conn, user, name):
    """Add equipment to the administrator's company."""

    company_id = require_company_admin(
        user,
        "inventory:write"
    )

    name = domain.validate_item_name(name)

    # Company ownership comes from the authenticated account,
    # never from a company ID supplied by the client.
    return repository.create_item(
        conn,
        company_id,
        name
    )


def edit_item(
    conn, user, item_id, name=None, active=None
):
    """Modify or deactivate company-owned equipment."""

    company_id = require_company_admin(
        user,
        "inventory:write"
    )

    name, active = domain.validate_item_update(
        name,
        active
    )

    item = repository.update_item(
        conn,
        company_id,
        item_id,
        name,
        active
    )

    # Return the same error for nonexistent equipment
    # and equipment belonging to another company.
    if item is None:
        raise ItemNotFound()

    return item


def get_company_reservations(conn, user):
    """Retrieve reservations belonging to the administrator's company."""

    company_id = require_company_admin(
        user,
        "company:reservations:read"
    )

    return repository.company_reservations(
        conn,
        company_id
    )


# --------------------------------------------------
# Customer reservation operations
# --------------------------------------------------

def reserve(
    conn, user, item_id, start_date, end_date,
    idempotency_key, notes=None
):
    """Create a concurrency-safe and idempotent reservation."""

    # Only customers with write permission can reserve equipment.
    require_customer(user)
    require_scope(user, "reservations:write")

    user_id = user["id"]

    # Validate the request using the domain layer.
    domain.validate_idempotency_key(idempotency_key)
    domain.validate_dates(start_date, end_date)
    domain.validate_notes(notes)

    # Generate a consistent hash of the reservation parameters.
    request_hash = domain.reservation_request_hash(
        item_id,
        start_date,
        end_date,
        notes
    )

    # Attempt to register the idempotency key.
    registered = repository.register_idempotency_key(
        conn,
        user_id,
        idempotency_key,
        request_hash
    )

    # Handle retries of previously successful requests.
    if not registered:

        record = repository.get_idempotency_record(
            conn,
            user_id,
            idempotency_key
        )

        if not domain.matches_original_request(
            record["request_hash"],
            request_hash
        ):
            raise IdempotencyKeyReuse()

        # Preserve the original successful response.
        # This remains true even if the reservation
        # has subsequently been cancelled.
        return record["response_body"]

    # Acquire a pessimistic lock on the requested item.
    item = repository.lock_item(conn, item_id)

    if item is None:
        raise ItemNotFound()

    # The repository returns:
    # (id, active, company_id).
    #
    # Reject new reservations for inactive equipment.
    if not item[1]:
        raise ItemUnavailable()

    # Retrieve existing confirmed reservations.
    reservations = repository.confirmed_reservations(
        conn,
        item_id
    )

    # Prevent overlapping reservations.
    if not domain.validate_availability(
        start_date,
        end_date,
        reservations
    ):
        raise ItemUnavailable()

    # Create the reservation, including optional notes.
    response = repository.create_reservation(
        conn,
        user_id,
        item_id,
        start_date,
        end_date,
        notes
    )

    # Retrieve the customer's email address.
    customer_email = repository.find_user_email(
        conn,
        user_id
    )

    # Prepare the notification payload.
    notification_payload = {
        "reservation_id": response["id"],
        "customer_email": customer_email,
        "item_id": item_id,
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat()
    }

    # Store the notification in the transactional outbox.
    repository.create_outbox_event(
        conn,
        response["id"],
        notification_payload
    )

    # Store the successful response for future retries.
    repository.save_idempotency_response(
        conn,
        user_id,
        idempotency_key,
        response
    )

    return response


def my_reservations(conn, user):
    """Retrieve only the authenticated customer's reservations."""

    require_customer(user)
    require_scope(user, "reservations:read")

    return repository.user_reservations(
        conn,
        user["id"]
    )


def cancel_reservation(conn, user, reservation_id):
    """Safely cancel a customer's existing reservation."""

    require_customer(user)
    require_scope(user, "reservations:write")

    user_id = user["id"]

    # Retrieve the reservation and verify ownership.
    reservation = repository.find_reservation(
        conn,
        reservation_id,
        user_id
    )

    if reservation is None:
        raise ReservationNotFound()

    # Acquire the same item lock used by reservation creation.
    # This coordinates concurrent bookings and cancellations.
    item = repository.lock_item(
        conn,
        reservation["item_id"]
    )

    if item is None:
        raise ItemNotFound()

    # Re-read the reservation after acquiring the lock.
    # Another request may have cancelled it while we waited.
    reservation = repository.find_reservation(
        conn,
        reservation_id,
        user_id
    )

    if reservation is None:
        raise ReservationNotFound()

    # Make repeated cancellation requests idempotent.
    if reservation["status"] == "cancelled":
        return reservation

    # Use PostgreSQL's current date to remain consistent
    # with the repository's cancellation conditions.
    current_date = conn.execute(
        "SELECT CURRENT_DATE"
    ).fetchone()[0]

    # Prevent cancellation of rentals that have already started.
    if not domain.can_cancel_reservation(
        reservation,
        current_date
    ):
        raise CancellationNotAllowed()

    # Update the reservation without deleting its record.
    cancelled = repository.cancel_reservation(
        conn,
        reservation_id,
        user_id
    )

    if cancelled is None:
        raise CancellationNotAllowed()

    return cancelled