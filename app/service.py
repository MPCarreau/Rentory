"""Use-case layer: atomic check-and-insert under an item row lock."""

from app import domain, repository


class ItemNotFound(Exception):
    pass


class ItemUnavailable(Exception):
    pass


def reserve(conn, user_id, item_id, start_date, end_date):

    # Validate the requested dates in the domain layer.
    domain.validate_dates(start_date, end_date)

    # Acquire the item lock before checking availability.
    if repository.lock_item(conn, item_id) is None:
        raise ItemNotFound()

    # Retrieve existing confirmed reservations.
    reservations = repository.confirmed_reservations(conn, item_id)

    # Apply the domain availability rule.
    if not domain.validate_availability(
        start_date, end_date, reservations
    ):
        raise ItemUnavailable()

    # Create the reservation.
    return repository.create_reservation(
        conn, user_id, item_id, start_date, end_date
    )