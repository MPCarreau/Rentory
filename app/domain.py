from datetime import date


def validate_dates(start_date: date, end_date: date):
    """Pure business rule; no SQL, HTTP, or JWT dependencies."""
    if end_date <= start_date:
        raise ValueError("end_date must be after start_date")


