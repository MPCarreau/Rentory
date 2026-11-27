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
    conn,
    user,
    item_id,
    start_date,
    end_date,
    idempotency_key
):
    """Create a reservation and schedule its notification atomically."""

    # 1. Verify authorization.
    require_scope(user, "reservations:write")

    user_id = user["id"]

    # 2. Validate the request.
    domain.validate_idempotency_key(idempotency_key)
    domain.validate_dates(start_date, end_date)

    request_hash = domain.reservation_request_hash(
        item_id,
        start_date,
        end_date
    )

    # 3. Register the idempotency key.
    registered = repository.register_idempotency_key(
        conn,
        user_id,
        idempotency_key,
        request_hash
    )

    # 4. Replay an existing successful request.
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

        return record["response_body"]

    # 5. Lock the item to prevent concurrent double-booking.
    if repository.lock_item(conn, item_id) is None:
        raise ItemNotFound()

    # 6. Verify availability.
    reservations = repository.confirmed_reservations(
        conn,
        item_id
    )

    if not domain.validate_availability(
        start_date,
        end_date,
        reservations
    ):
        raise ItemUnavailable()

    # 7. Create the reservation.
    response = repository.create_reservation(
        conn,
        user_id,
        item_id,
        start_date,
        end_date
    )

    # 8. Retrieve the authenticated user's email.
    customer_email = repository.find_user_email(
        conn,
        user_id
    )

    # 9. Prepare the notification payload.
    notification_payload = {
        "reservation_id": response["id"],
        "customer_email": customer_email,
        "item_id": item_id,
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat()
    }

    # 10. Store the notification task in the outbox.
    # This occurs within the same database transaction
    # as reservation creation.
    repository.create_outbox_event(
        conn,
        response["id"],
        notification_payload
    )

    # 11. Save the successful idempotent response.
    repository.save_idempotency_response(
        conn,
        user_id,
        idempotency_key,
        response
    )

    # 12. Return without contacting the foreign service.
    return response


def my_reservations(conn, user):
    """Retrieve only the authenticated user's reservations."""

    require_scope(user, "reservations:read")

    return repository.user_reservations(
        conn,
        user["id"]
    )