from datetime import date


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