from datetime import date
import hashlib
import json


def validate_dates(start_date: date, end_date: date):
    """Validate the requested rental period."""

    # Ensure the rental ends after it begins.
    # Reject reversed dates and zero-length rental periods.
    if end_date <= start_date:
        raise ValueError("end_date must be after start_date")


def overlaps(
    start_a: date,
    end_a: date,
    start_b: date,
    end_b: date
) -> bool:
    """Determine whether two rental periods overlap."""

    # Two periods overlap when each begins before the other ends.
    # Adjacent rental periods are permitted because the end date
    # is treated as exclusive.
    return start_a < end_b and start_b < end_a


def validate_availability(start_date, end_date, reservations):
    """Determine whether the requested rental period is available."""

    # Compare the requested rental period against each
    # existing confirmed reservation.
    for reservation in reservations:

        # Reject availability if an existing reservation
        # overlaps with the requested rental period.
        if overlaps(
            start_date,
            end_date,
            reservation["start_date"],
            reservation["end_date"]
        ):
            return False

    # No overlapping reservations were found.
    return True


def reservation_request_hash(
    item_id, start_date, end_date, notes=None
):
    """Generate a consistent hash of the reservation parameters."""

    # Build a consistent representation of the reservation request.
    # Convert dates into ISO-formatted strings for serialization.
    payload = {
        "item_id": item_id,
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat()
    }

    # Include notes only when they are provided.
    # This preserves the original hash for older requests without notes
    # and ensures backward compatibility with existing idempotency records.
    if notes is not None:
        payload["notes"] = notes

    # Sort the keys to ensure consistent serialization,
    # regardless of the order of the original request properties.
    serialized = json.dumps(payload, sort_keys=True)

    # Generate a SHA-256 hash of the reservation parameters.
    # The hash is used to determine whether an idempotent retry
    # contains the same parameters as the original request.
    return hashlib.sha256(
        serialized.encode("utf-8")
    ).hexdigest()


def validate_idempotency_key(key):
    """Require a valid idempotency key."""

    # Every reservation creation request must provide
    # an idempotency key to support safe retries.
    if key is None:
        raise ValueError("Idempotency key is required")

    # Reject empty keys, whitespace-only keys and keys
    # exceeding the maximum permitted length.
    if not key.strip() or len(key) > 255:
        raise ValueError("Invalid idempotency key")


def matches_original_request(original_hash, request_hash):
    """Determine whether a retry matches the original request."""

    # Compare the stored hash against the current request hash.
    # Matching hashes indicate that the reservation parameters
    # have not changed since the original request.
    return original_hash == request_hash


def validate_notes(notes):
    """Validate optional reservation notes."""

    # Notes are optional. Existing clients can continue
    # creating reservations without providing this field.
    if notes is None:
        return

    # Ensure notes contain text rather than another data type.
    if not isinstance(notes, str):
        raise ValueError("notes must be a string")

    # Enforce the maximum length defined in the API contract
    # and supported by the database column.
    if len(notes) > 500:
        raise ValueError("notes must not exceed 500 characters")

    # PostgreSQL does not support null characters in text fields.
    # Reject them before attempting to persist the reservation.
    if "\x00" in notes:
        raise ValueError("notes must not contain null characters")