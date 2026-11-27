"""Live-server tests for reservation idempotency."""

import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import requests

from app.database import connect

import os
from dotenv import load_dotenv

load_dotenv()


BASE = "http://127.0.0.1:8000"


# --------------------------------------------------
# Test helpers
# --------------------------------------------------

def login():
    """Authenticate as a user with reservation permissions."""

    response = requests.post(
        f"{BASE}/auth/login",
        json={
            "email": os.environ["TEST_BOOKER_EMAIL"],
            "password": os.environ["TEST_BOOKER_PASSWORD"]
        },
        timeout=10
    )

    assert response.status_code == 200, response.text

    return {
        "Authorization": f"Bearer {response.json()['access_token']}"
    }


def unique_body():
    """Generate a randomized rental period."""

    offset = uuid.uuid4().int % 100000
    start = date(2030, 1, 1) + timedelta(days=offset)

    return {
        "item_id": 1,
        "start_date": start.isoformat(),
        "end_date": (start + timedelta(days=2)).isoformat()
    }


def reserve(headers, body, key=None):
    """Submit a reservation with an optional idempotency key."""

    request_headers = dict(headers)

    if key is not None:
        request_headers["Idempotency-Key"] = key

    return requests.post(
        f"{BASE}/reservations",
        headers=request_headers,
        json=body,
        timeout=30
    )


def get_record(key):
    """Retrieve the database record associated with a test key."""

    with connect() as conn:
        return conn.execute(
            """SELECT request_hash, response_body, created_at
               FROM reservation_idempotency
               WHERE idempotency_key = %s
                 AND user_id = (
                     SELECT id FROM users
                     WHERE email = %s
                 )""",
            (key, os.environ["TEST_BOOKER_EMAIL"])
        ).fetchone()


def count_reservations(body):
    """Count reservations matching the test equipment and dates."""

    with connect() as conn:
        row = conn.execute(
            """SELECT COUNT(*)
               FROM reservations
               WHERE item_id = %s
                 AND start_date = %s
                 AND end_date = %s""",
            (
                body["item_id"],
                body["start_date"],
                body["end_date"]
            )
        ).fetchone()

    return row[0]


# --------------------------------------------------
# 1. Successful response replay
# --------------------------------------------------

def test_identical_request_replay():
    """An identical retry must return the original response."""

    headers = login()
    body = unique_body()
    key = str(uuid.uuid4())

    first = reserve(headers, body, key)
    second = reserve(headers, body, key)

    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text

    # Both responses must describe the same reservation.
    assert first.json() == second.json()

    # Only one reservation must exist in PostgreSQL.
    assert count_reservations(body) == 1


# --------------------------------------------------
# 2. Key reuse with different parameters
# --------------------------------------------------

def test_key_reuse_different_payload():
    """An active key cannot identify a different operation."""

    headers = login()
    key = str(uuid.uuid4())

    first_body = unique_body()

    first = reserve(headers, first_body, key)

    assert first.status_code == 201, first.text

    # Change the rental period while keeping it valid.
    second_body = dict(first_body)

    second_body["end_date"] = (
        date.fromisoformat(first_body["end_date"])
        + timedelta(days=1)
    ).isoformat()

    second = reserve(headers, second_body, key)

    assert second.status_code == 422, second.text
    assert second.json()["detail"] == "idempotency_key_reuse"


# --------------------------------------------------
# 3. Missing key
# --------------------------------------------------

def test_missing_idempotency_key():
    """Reservation creation requires an idempotency key."""

    response = reserve(login(), unique_body())

    assert response.status_code == 422, response.text
    assert response.json()["detail"] == "idempotency_key_required"


# --------------------------------------------------
# 4. Empty key
# --------------------------------------------------

def test_empty_idempotency_key():
    """An empty idempotency key must be rejected."""

    response = reserve(login(), unique_body(), "")

    assert response.status_code == 422, response.text
    assert response.json()["detail"] == "invalid_idempotency_key"


# --------------------------------------------------
# 5. Oversized key
# --------------------------------------------------

def test_oversized_idempotency_key():
    """Keys cannot exceed 255 characters."""

    key = "a" * 256

    response = reserve(login(), unique_body(), key)

    assert response.status_code == 422, response.text
    assert response.json()["detail"] == "invalid_idempotency_key"


# --------------------------------------------------
# 6. Concurrent identical retries
# --------------------------------------------------

def test_concurrent_identical_retries():
    """Ten concurrent retries must create only one reservation."""

    headers = login()
    body = unique_body()
    key = str(uuid.uuid4())

    # All requests intentionally use the same key and payload.
    def attempt(_):
        response = reserve(headers, body, key)
        return response.status_code, response.json()

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(attempt, range(10)))

    # Every request should receive a successful response.
    assert all(
        code == 201 for code, _ in results
    ), results

    # Every response must contain the same reservation ID.
    reservation_ids = {
        payload["id"] for _, payload in results
    }

    assert len(reservation_ids) == 1

    # Verify that every response body is identical.
    original_response = results[0][1]

    assert all(
        payload == original_response
        for _, payload in results
    )

    # Confirm that only one database reservation exists.
    assert count_reservations(body) == 1

    print("\nConcurrent retries: 10")
    print("Successful responses: 10")
    print("Unique reservation IDs: 1")
    print("Database reservations: 1")


# --------------------------------------------------
# 7. Failed reservation rollback
# --------------------------------------------------

def test_failed_reservation_rollback():
    """An unsuccessful reservation must not consume its key."""

    headers = login()
    body = unique_body()

    # Create the initial reservation.
    first = reserve(
        headers, body, str(uuid.uuid4())
    )

    assert first.status_code == 201, first.text

    # Attempt an overlapping booking with a different key.
    failed_key = str(uuid.uuid4())

    failed = reserve(headers, body, failed_key)

    assert failed.status_code == 409, failed.text
    assert failed.json()["detail"] == "item_unavailable"

    # The failed transaction must not leave an idempotency record.
    assert get_record(failed_key) is None

    # Move the rental period beyond the original reservation.
    new_body = dict(body)

    new_start = date.fromisoformat(body["end_date"])

    new_body["start_date"] = new_start.isoformat()
    new_body["end_date"] = (
        new_start + timedelta(days=2)
    ).isoformat()

    # The failed key can now identify a successful operation.
    retry = reserve(headers, new_body, failed_key)

    assert retry.status_code == 201, retry.text
    assert get_record(failed_key) is not None


# --------------------------------------------------
# 8. Expired key reuse
# --------------------------------------------------

def test_expired_key_reuse():
    """A key older than 24 hours can identify a new operation."""

    headers = login()
    key = str(uuid.uuid4())
    first_body = unique_body()

    first = reserve(headers, first_body, key)

    assert first.status_code == 201, first.text

    original_id = first.json()["id"]

    # Simulate expiration without waiting 24 hours.
    with connect() as conn:
        conn.execute(
            """UPDATE reservation_idempotency
               SET created_at = NOW() - INTERVAL '25 hours'
               WHERE idempotency_key = %s
                 AND user_id = %s""",
            (key, first.json()["user_id"])
        )

    # Select a different, non-overlapping rental period.
    second_body = dict(first_body)

    new_start = date.fromisoformat(first_body["end_date"])

    second_body["start_date"] = new_start.isoformat()
    second_body["end_date"] = (
        new_start + timedelta(days=2)
    ).isoformat()

    # Reuse the expired key with the new request.
    second = reserve(headers, second_body, key)

    assert second.status_code == 201, second.text

    # The expired key must produce a new reservation.
    assert second.json()["id"] != original_id

    # The stored response must now identify the new reservation.
    record = get_record(key)

    assert record[1]["id"] == second.json()["id"]

    # The new operation must also support identical retries.
    replay = reserve(headers, second_body, key)

    assert replay.status_code == 201, replay.text
    assert replay.json() == second.json()

    # Expiration must not delete or cancel the original booking.
    with connect() as conn:
        original = conn.execute(
            """SELECT status FROM reservations
               WHERE id = %s""",
            (original_id,)
        ).fetchone()

    assert original is not None
    assert original[0] == "confirmed"


# --------------------------------------------------
# 9. Replay does not extend retention
# --------------------------------------------------

def test_replay_does_not_extend_retention():
    """Replaying a response must not refresh its timestamp."""

    headers = login()
    body = unique_body()
    key = str(uuid.uuid4())

    first = reserve(headers, body, key)

    assert first.status_code == 201, first.text

    original_record = get_record(key)
    original_timestamp = original_record[2]

    # Replay the successful request.
    second = reserve(headers, body, key)

    assert second.status_code == 201, second.text
    assert first.json() == second.json()

    updated_record = get_record(key)
    updated_timestamp = updated_record[2]

    # The original retention timestamp must remain unchanged.
    assert original_timestamp == updated_timestamp