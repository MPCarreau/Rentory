"""Business rules and domain-level validation."""

from datetime import date
import hashlib
import json
import re


# --------------------------------------------------
# Account validation
# --------------------------------------------------

def validate_email(email):
    """Validate and normalize an account email address."""

    if not isinstance(email, str):
        raise ValueError("invalid_email")

    email = email.strip().lower()

    if len(email) > 254:
        raise ValueError("invalid_email")

    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise ValueError("invalid_email")

    if "\x00" in email:
        raise ValueError("invalid_email")

    return email


def validate_password(password):
    """Validate passwords before bcrypt hashing."""

    if not isinstance(password, str):
        raise ValueError("invalid_password")

    if len(password) < 8:
        raise ValueError("password_too_short")

    # bcrypt supports passwords of up to 72 bytes.
    if len(password.encode("utf-8")) > 72:
        raise ValueError("password_too_long")

    if "\x00" in password:
        raise ValueError("invalid_password")


# --------------------------------------------------
# Company and inventory validation
# --------------------------------------------------

def validate_company_name(name):
    """Validate and normalize a company name."""

    if not isinstance(name, str):
        raise ValueError("invalid_company_name")

    name = name.strip()

    if not name or len(name) > 150 or "\x00" in name:
        raise ValueError("invalid_company_name")

    return name


def validate_item_name(name):
    """Validate and normalize an equipment name."""

    if not isinstance(name, str):
        raise ValueError("invalid_item_name")

    name = name.strip()

    if not name or len(name) > 150 or "\x00" in name:
        raise ValueError("invalid_item_name")

    return name


def validate_item_update(name=None, active=None):
    """Validate an inventory modification."""

    # Require at least one modification.
    if name is None and active is None:
        raise ValueError("empty_item_update")

    if name is not None:
        name = validate_item_name(name)

    if active is not None and not isinstance(active, bool):
        raise ValueError("invalid_active_status")

    return name, active


# --------------------------------------------------
# Reservation validation
# --------------------------------------------------

def validate_dates(start_date: date, end_date: date):
    """Validate the requested rental period."""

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

    # Adjacent rental periods are permitted because
    # the end date is treated as exclusive.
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


def can_cancel_reservation(reservation, current_date):
    """Determine whether a confirmed reservation can be cancelled."""

    # Cancellation is permitted only before the rental begins.
    return (
        reservation["status"] == "confirmed"
        and reservation["start_date"] > current_date
    )


def validate_notes(notes):
    """Validate optional reservation notes."""

    if notes is None:
        return

    if not isinstance(notes, str):
        raise ValueError("notes must be a string")

    if len(notes) > 500:
        raise ValueError("notes must not exceed 500 characters")

    # PostgreSQL does not support null characters in text.
    if "\x00" in notes:
        raise ValueError("notes must not contain null characters")


# --------------------------------------------------
# Idempotency validation
# --------------------------------------------------

def reservation_request_hash(
    item_id, start_date, end_date, notes=None
):
    """Generate a consistent hash of the reservation parameters."""

    payload = {
        "item_id": item_id,
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat()
    }

    # Preserve the original hash for requests without notes.
    # This maintains compatibility with existing records.
    if notes is not None:
        payload["notes"] = notes

    serialized = json.dumps(payload, sort_keys=True)

    return hashlib.sha256(
        serialized.encode("utf-8")
    ).hexdigest()


def validate_idempotency_key(key):
    """Require a valid idempotency key."""

    if key is None:
        raise ValueError("Idempotency key is required")

    if not key.strip() or len(key) > 255:
        raise ValueError("Invalid idempotency key")

    if "\x00" in key:
        raise ValueError("Invalid idempotency key")


def matches_original_request(original_hash, request_hash):
    """Determine whether a retry matches the original request."""

    return original_hash == request_hash