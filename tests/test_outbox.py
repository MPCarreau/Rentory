"""Tests for transactional outbox correctness."""

import uuid
from datetime import date, timedelta

import pytest
import requests

from app.database import connect
from app import service, repository

import os
from dotenv import load_dotenv

load_dotenv()


BASE = "http://127.0.0.1:8000"


# --------------------------------------------------
# Helpers
# --------------------------------------------------

def login():

    response = requests.post(
        f"{BASE}/auth/login",
        json={
            "email": os.environ["TEST_BOOKER_EMAIL"],
            "password": os.environ["TEST_BOOKER_PASSWORD"]
        },
        timeout=10
    )

    assert response.status_code == 200

    return {
        "Authorization": f"Bearer {response.json()['access_token']}"
    }


def unique_body(isolated_item):
    """
    Generate a reservation for isolated test equipment.
    """

    start = date.today() + timedelta(days=30)

    return {
        "item_id": isolated_item,
        "start_date": start.isoformat(),
        "end_date": (
            start + timedelta(days=2)
        ).isoformat()
    }

def reserve(headers, body, key):

    request_headers = dict(headers)
    request_headers["Idempotency-Key"] = key

    return requests.post(
        f"{BASE}/reservations",
        headers=request_headers,
        json=body,
        timeout=30
    )


def get_outbox_events(reservation_id):

    with connect() as conn:

        return conn.execute(
            """
            SELECT event_type, payload, status,
                   idempotency_key, attempts
            FROM outbox_events
            WHERE reservation_id = %s
            """,
            (reservation_id,)
        ).fetchall()


# --------------------------------------------------
# 1. Successful reservation creates an outbox event
# --------------------------------------------------

def test_reservation_creates_outbox_event(isolated_item):

    headers = login()
    body = unique_body(isolated_item)

    response = reserve(
        headers,
        body,
        str(uuid.uuid4())
    )

    assert response.status_code == 201, response.text

    reservation_id = response.json()["id"]

    events = get_outbox_events(reservation_id)

    assert len(events) == 1

    event_type, payload, status, key, attempts = events[0]

    assert event_type == "reservation_confirmation"
    assert status == "pending"
    assert attempts == 0

    assert payload["reservation_id"] == reservation_id
    assert payload["customer_email"] == os.environ["TEST_BOOKER_EMAIL"]
    assert payload["item_id"] == body["item_id"]
    assert payload["start_date"] == body["start_date"]
    assert payload["end_date"] == body["end_date"]

    assert key == f"reservation-confirmation-{reservation_id}"

    print("\nPASS: Reservation creates one pending notification")


# --------------------------------------------------
# 2. Idempotent replay creates no duplicate event
# --------------------------------------------------

def test_replay_does_not_duplicate_outbox(isolated_item):

    headers = login()
    body = unique_body(isolated_item)
    key = str(uuid.uuid4())

    first = reserve(headers, body, key)
    second = reserve(headers, body, key)

    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text

    assert first.json() == second.json()

    reservation_id = first.json()["id"]

    events = get_outbox_events(reservation_id)

    assert len(events) == 1

    print("\nPASS: Idempotent replay creates no duplicate notification")


# --------------------------------------------------
# 3. Rejected reservation creates no outbox event
# --------------------------------------------------

def test_rejected_reservation_creates_no_outbox(isolated_item):

    headers = login()
    body = unique_body(isolated_item)

    first = reserve(
        headers,
        body,
        str(uuid.uuid4())
    )

    assert first.status_code == 201, first.text

    with connect() as conn:

        before = conn.execute(
            "SELECT COUNT(*) FROM outbox_events"
        ).fetchone()[0]

    # Attempt to reserve the same unavailable item.
    second = reserve(
        headers,
        body,
        str(uuid.uuid4())
    )

    assert second.status_code == 409, second.text

    with connect() as conn:

        after = conn.execute(
            "SELECT COUNT(*) FROM outbox_events"
        ).fetchone()[0]

    assert before == after

    print("\nPASS: Rejected reservation creates no notification")


# --------------------------------------------------
# 4. Outbox failure rolls back the transaction
# --------------------------------------------------

def test_outbox_failure_rolls_back_reservation(monkeypatch, isolated_item):

    body = unique_body(isolated_item)
    key = str(uuid.uuid4())

    start = date.fromisoformat(body["start_date"])
    end = date.fromisoformat(body["end_date"])

    with connect() as conn:

        user_record = repository.find_user_by_email(
            conn,
            os.environ["TEST_BOOKER_EMAIL"]
        )

    user = {
        "id": user_record["id"],
        "scopes": {
            "reservations:read",
            "reservations:write"
        }
    }

    # Simulate a failure after inserting the outbox event.
    original_create = repository.create_outbox_event

    def failing_outbox(*args, **kwargs):

        original_create(*args, **kwargs)

        raise RuntimeError("Simulated outbox failure")

    monkeypatch.setattr(
        repository,
        "create_outbox_event",
        failing_outbox
    )

    # The database context manager must roll back.
    with pytest.raises(
        RuntimeError,
        match="Simulated outbox failure"
    ):

        with connect() as conn:

            service.reserve(
                conn,
                user,
                body["item_id"],
                start,
                end,
                key
            )

    # Verify that no partial records were committed.
    with connect() as conn:

        reservation_count = conn.execute(
            """
            SELECT COUNT(*)
            FROM reservations
            WHERE user_id = %s
              AND item_id = %s
              AND start_date = %s
              AND end_date = %s
            """,
            (
                user["id"],
                body["item_id"],
                start,
                end
            )
        ).fetchone()[0]

        idempotency_count = conn.execute(
            """
            SELECT COUNT(*)
            FROM reservation_idempotency
            WHERE user_id = %s
              AND idempotency_key = %s
            """,
            (user["id"], key)
        ).fetchone()[0]

        outbox_count = conn.execute(
            """
            SELECT COUNT(*)
            FROM outbox_events
            WHERE payload->>'customer_email' = %s
              AND payload->>'item_id' = %s
              AND payload->>'start_date' = %s
              AND payload->>'end_date' = %s
            """,
            (
                os.environ["TEST_BOOKER_EMAIL"],
                str(body["item_id"]),
                body["start_date"],
                body["end_date"]
            )
        ).fetchone()[0]

    assert reservation_count == 0
    assert idempotency_count == 0
    assert outbox_count == 0

    print("\nPASS: Outbox failure rolls back the entire transaction")