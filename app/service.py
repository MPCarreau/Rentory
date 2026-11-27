"""Use-case layer: authorization, atomic reservations
and idempotent requests."""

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


# --------------------------------------------------
# Service-layer authorization
# --------------------------------------------------

def require_scope(user, required_scope):

    # Verify that the authenticated user has the
    # permission required to execute this operation.
    if required_scope not in user.get("scopes", set()):
        raise InsufficientScope()


# --------------------------------------------------
# Reservation creation
# --------------------------------------------------

def reserve(conn, user, item_id, start_date, end_date,
            idempotency_key):

    # Enforce authorization before performing any
    # business operation or modifying the database.
    require_scope(user, "reservations:write")

    # Obtain the user ID from the authenticated identity.
    user_id = user["id"]

    # Validate the request.
    domain.validate_idempotency_key(idempotency_key)
    domain.validate_dates(start_date, end_date)

    # Generate a fingerprint of the request.
    request_hash = domain.reservation_request_hash(
        item_id, start_date, end_date
    )

    # Attempt to register the idempotency key.
    registered = repository.register_idempotency_key(
        conn, user_id, idempotency_key, request_hash
    )

    # If the key already exists, handle the retry.
    if not registered:
        record = repository.get_idempotency_record(
            conn, user_id, idempotency_key
        )

        if not domain.matches_original_request(
            record["request_hash"], request_hash
        ):
            raise IdempotencyKeyReuse()

        return record["response_body"]

    # Acquire the item lock.
    if repository.lock_item(conn, item_id) is None:
        raise ItemNotFound()

    # Retrieve existing confirmed reservations.
    reservations = repository.confirmed_reservations(
        conn, item_id
    )

    # Validate availability in the domain layer.
    if not domain.validate_availability(
        start_date, end_date, reservations
    ):
        raise ItemUnavailable()

    # Create the reservation.
    response = repository.create_reservation(
        conn, user_id, item_id, start_date, end_date
    )

    # Store the successful response for future retries.
    repository.save_idempotency_response(
        conn, user_id, idempotency_key, response
    )

    return response


# --------------------------------------------------
# Personal reservation retrieval
# --------------------------------------------------

def my_reservations(conn, user):

    # Enforce read permission at the service layer.
    require_scope(user, "reservations:read")

    # Retrieve only reservations belonging to the
    # authenticated user.
    return repository.user_reservations(
        conn, user["id"]
    )