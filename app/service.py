"""Use-case layer: authorization, atomic reservations,
idempotent requests and asynchronous notifications."""

from app import domain, repository


class ItemNotFound(Exception):
    pass


class ItemUnavailable(Exception):
    pass


class IdempotencyKeyReuse(Exception):
    pass


class InsufficientScope(Exception):
    pass


def require_scope(user, required_scope):
    """Enforce authorization within the service layer."""

    if required_scope not in user.get("scopes", set()):
        raise InsufficientScope()


def reserve(
    conn, user, item_id, start_date, end_date,
    idempotency_key, notes=None
):
    """Create a concurrency-safe and idempotent reservation."""

    # Ensure the authenticated user has permission
    # to create reservations.
    require_scope(user, "reservations:write")

    user_id = user["id"]

    # Validate the request using the domain layer.
    domain.validate_idempotency_key(idempotency_key)
    domain.validate_dates(start_date, end_date)
    domain.validate_notes(notes)

    # Generate a hash of the reservation parameters.
    # Requests without notes retain their original hash.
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

    # If the key already exists, determine whether
    # this request is a valid retry.
    if not registered:

        record = repository.get_idempotency_record(
            conn,
            user_id,
            idempotency_key
        )

        # Reject reuse of the same key with different parameters.
        if not domain.matches_original_request(
            record["request_hash"],
            request_hash
        ):
            raise IdempotencyKeyReuse()

        # Return the original response without creating
        # another reservation or notification.
        return record["response_body"]

    # Acquire a pessimistic row lock on the requested item.
    # Concurrent requests must wait until the transaction ends.
    if repository.lock_item(conn, item_id) is None:
        raise ItemNotFound()

    # Retrieve existing confirmed reservations for the item.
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

    # Retrieve the customer's email address for notification.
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
    # The reservation and notification event are committed
    # together in the same database transaction.
    repository.create_outbox_event(
        conn,
        response["id"],
        notification_payload
    )

    # Store the successful response for future idempotent retries.
    repository.save_idempotency_response(
        conn,
        user_id,
        idempotency_key,
        response
    )

    return response


def my_reservations(conn, user):
    """Retrieve only the authenticated user's reservations."""

    require_scope(user, "reservations:read")

    return repository.user_reservations(
        conn,
        user["id"]
    )