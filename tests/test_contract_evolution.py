import os
import json
import hashlib
import uuid
from datetime import date, timedelta

import pytest
import requests
from dotenv import load_dotenv

from app.database import connect

# Demonstrates that the new notes field works and remains backward-compatible with version 0.3.0 of the API.

load_dotenv()

BASE_URL = "http://127.0.0.1:8000"


@pytest.fixture
def headers():
    """Authenticate a user with reservation permissions."""

    response = requests.post(
        f"{BASE_URL}/auth/login",
        json={
            "email": os.environ["TEST_BOOKER_EMAIL"],
            "password": os.environ["TEST_BOOKER_PASSWORD"]
        },
        timeout=10
    )

    assert response.status_code == 200

    return {
        "Authorization": f"Bearer {response.json()['access_token']}",
        "Idempotency-Key": str(uuid.uuid4())
    }


@pytest.fixture
def payload():
    """Generate an available rental period for testing."""

    with connect() as conn:

        # Attempt to find an available rental period.
        for _ in range(100):

            # Generate a random one-day rental period.
            offset = uuid.uuid4().int % 100000
            start = date(2030, 1, 1) + timedelta(days=offset)
            end = start + timedelta(days=1)

            # Check whether an existing confirmed reservation
            # overlaps with the generated rental period.
            existing = conn.execute(
                """
                SELECT id
                FROM reservations
                WHERE item_id = %s
                  AND status = 'confirmed'
                  AND start_date < %s
                  AND end_date > %s
                LIMIT 1
                """,
                (1, end, start)
            ).fetchone()

            # Return the request only if the period is available.
            if existing is None:
                return {
                    "item_id": 1,
                    "start_date": start.isoformat(),
                    "end_date": end.isoformat()
                }

    # Fail explicitly if no available rental period was found.
    pytest.fail("Could not find an available rental period")


def create_reservation(headers, payload):
    """Send a reservation creation request."""

    return requests.post(
        f"{BASE_URL}/reservations",
        headers=headers,
        json=payload,
        timeout=10
    )


def test_old_client_without_notes(headers, payload):
    """Verify that older clients can still create reservations."""

    response = create_reservation(headers, payload)

    assert response.status_code == 201

    # Preserve the original response structure.
    assert set(response.json()) == {
        "id",
        "user_id",
        "item_id",
        "start_date",
        "end_date",
        "status"
    }


def test_notes_stored_and_retrieved(headers, payload):
    """Verify that notes are persisted and returned."""

    payload["notes"] = "Handle equipment carefully"

    response = create_reservation(headers, payload)

    assert response.status_code == 201
    assert response.json()["notes"] == payload["notes"]

    reservation_id = response.json()["id"]

    # Retrieve the authenticated user's reservations.
    result = requests.get(
        f"{BASE_URL}/reservations/me",
        headers=headers,
        timeout=10
    )

    assert result.status_code == 200

    # Locate the newly created reservation.
    reservation = next(
        r for r in result.json()
        if r["id"] == reservation_id
    )

    assert reservation["notes"] == payload["notes"]

    # Verify that the notes were persisted in PostgreSQL.
    with connect() as conn:
        row = conn.execute(
            "SELECT notes FROM reservations WHERE id = %s",
            (reservation_id,)
        ).fetchone()

    assert row[0] == payload["notes"]


def test_notes_maximum_length(headers, payload):
    """Verify that exactly 500 characters are accepted."""

    payload["notes"] = "a" * 500

    response = create_reservation(headers, payload)

    assert response.status_code == 201
    assert response.json()["notes"] == payload["notes"]


def test_notes_exceed_maximum_length(headers, payload):
    """Reject notes exceeding the contract's length limit."""

    payload["notes"] = "a" * 501

    response = create_reservation(headers, payload)

    assert response.status_code == 422


def test_identical_notes_idempotency(headers, payload):
    """Verify that identical notes permit an idempotent retry."""

    payload["notes"] = "Handle equipment carefully"

    first = create_reservation(headers, payload)
    second = create_reservation(headers, payload)

    assert first.status_code == 201
    assert second.status_code == 201

    # Both requests must return the original reservation.
    assert first.json() == second.json()


def test_changed_notes_idempotency(headers, payload):
    """Reject reuse of an idempotency key with different notes."""

    payload["notes"] = "Original instructions"

    first = create_reservation(headers, payload)

    assert first.status_code == 201

    # Change the notes while retaining the original key.
    payload["notes"] = "Different instructions"

    second = create_reservation(headers, payload)

    assert second.status_code == 422
    assert second.json()["detail"] == "idempotency_key_reuse"


def test_omitted_and_null_notes(headers, payload):
    """Verify that omitted notes and explicit null are equivalent."""

    first = create_reservation(headers, payload)

    assert first.status_code == 201

    # Retry the request with an explicit null value.
    payload["notes"] = None

    second = create_reservation(headers, payload)

    assert second.status_code == 201
    assert first.json() == second.json()


def test_legacy_idempotency_record(headers, payload):
    """Verify compatibility with version 0.3.0 idempotency records."""

    first = create_reservation(headers, payload)

    assert first.status_code == 201

    original_response = first.json()
    user_id = original_response["user_id"]

    # Reproduce the original version 0.3.0 hashing algorithm.
    legacy_hash = hashlib.sha256(
        json.dumps(payload, sort_keys=True).encode("utf-8")
    ).hexdigest()

    # Ensure the updated application generated the original hash.
    with connect() as conn:
        row = conn.execute(
            """
            SELECT request_hash
            FROM reservation_idempotency
            WHERE user_id = %s AND idempotency_key = %s
            """,
            (user_id, headers["Idempotency-Key"])
        ).fetchone()

        assert row[0] == legacy_hash

        # Simulate a cached response created before notes existed.
        conn.execute(
            """
            UPDATE reservation_idempotency
            SET response_body = %s::jsonb
            WHERE user_id = %s AND idempotency_key = %s
            """,
            (
                json.dumps(original_response),
                user_id,
                headers["Idempotency-Key"]
            )
        )

    # Retry against the simulated legacy record.
    second = create_reservation(headers, payload)

    assert second.status_code == 201
    assert second.json() == original_response