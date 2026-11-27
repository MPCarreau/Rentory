from datetime import date
import hashlib
import json


def validate_dates(start_date: date, end_date: date):
    """Validate the requested rental period."""
    if end_date <= start_date:
        raise ValueError("end_date must be after start_date")


def overlaps(
    start_a: date,
    end_a: date,
    start_b: date,
    end_b: date
) -> bool:
    """Determine whether two rental periods overlap."""
    return start_a < end_b and start_b < end_a


def validate_availability(start_date, end_date, reservations):
    """Determine whether the requested rental period is available."""
    for reservation in reservations:
        if overlaps(
            start_date,
            end_date,
            reservation["start_date"],
            reservation["end_date"]
        ):
            return False

    return True

def reservation_request_hash(item_id, start_date, end_date):
    """Generate a consistent fingerprint of the reservation request."""
    payload = {
        "item_id": item_id,
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
    }

    serialized = json.dumps(payload, sort_keys=True)

    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def validate_idempotency_key(key):
    """Require a valid idempotency key."""
    if key is None:
        raise ValueError("Idempotency key is required")

    if not key.strip() or len(key) > 255:
        raise ValueError("Invalid idempotency key")


def matches_original_request(original_hash, request_hash):
    """Determine whether a retry matches the original request."""
    return original_hash == request_hash