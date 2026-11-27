"""HTTP client for the foreign notification service."""

import os

import requests
from dotenv import load_dotenv


load_dotenv()


PROVIDER_URL = os.getenv(
    "NOTIFICATION_PROVIDER_URL",
    "http://127.0.0.1:8001"
)

TIMEOUT = float(
    os.getenv("NOTIFICATION_TIMEOUT", "3")
)


class TemporaryNotificationError(Exception):
    """A failure that may succeed if retried."""

    pass


class PermanentNotificationError(Exception):
    """A failure that requires human intervention."""

    pass


def send_notification(payload, idempotency_key):
    """Send a notification using a stable idempotency key."""

    try:

        response = requests.post(
            f"{PROVIDER_URL}/notifications",
            json=payload,
            headers={
                "Idempotency-Key": idempotency_key
            },
            timeout=TIMEOUT
        )

    except requests.exceptions.RequestException as exc:

        raise TemporaryNotificationError(
            "Notification provider communication failed"
        ) from exc

    # Successful notification acceptance.
    if response.status_code == 201:

        try:

            result = response.json()

        except ValueError as exc:

            raise TemporaryNotificationError(
                "Invalid provider response"
            ) from exc

        if (
            not isinstance(result, dict)
            or not result.get("notification_id")
            or result.get("status") != "accepted"
        ):

            raise TemporaryNotificationError(
                "Incomplete provider response"
            )

        return result

    # Temporary provider failures.
    if (
        response.status_code in (408, 429)
        or 500 <= response.status_code < 600
    ):

        raise TemporaryNotificationError(
            f"Provider returned {response.status_code}"
        )

    # Other responses require investigation.
    raise PermanentNotificationError(
        f"Provider returned {response.status_code}"
    )