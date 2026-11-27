
"""Integration tests for user isolation and per-user idempotency."""

import uuid
from datetime import date, timedelta

import requests

import os
from dotenv import load_dotenv

load_dotenv()


BASE = "http://127.0.0.1:8000"


# The cross-user isolation test verifies that users cannot
# access or interfere with other users' reservations.

# Data isolation: Users can retrieve only their own reservations.

# Idempotency isolation: Different users can use the same
# idempotency key without interfering with each other's operations.

# Response isolation: A user cannot retrieve another user's
# cached reservation response by reusing their idempotency key.


# --------------------------------------------------
# Test helpers
# --------------------------------------------------

def login(email, password):

    response = requests.post(
        f"{BASE}/auth/login",
        json={
            "email": email,
            "password": password
        },
        timeout=10
    )

    assert response.status_code == 200, response.text

    return {
        "Authorization": f"Bearer {response.json()['access_token']}"
    }


def login_users():

    first_user = login(
        os.environ["TEST_BOOKER_EMAIL"],
        os.environ["TEST_BOOKER_PASSWORD"]
    )

    second_user = login(
        os.environ["TEST_BOOKER2_EMAIL"],
        os.environ["TEST_BOOKER2_PASSWORD"]
    )

    return first_user, second_user


def unique_bodies(isolated_item):
    """
    Generate two non-overlapping rental periods
    for isolated test equipment.
    """

    start = date.today() + timedelta(days=30)

    first_body = {
        "item_id": isolated_item,
        "start_date": start.isoformat(),
        "end_date": (
            start + timedelta(days=2)
        ).isoformat()
    }

    second_body = {
        "item_id": isolated_item,
        "start_date": (
            start + timedelta(days=2)
        ).isoformat(),
        "end_date": (
            start + timedelta(days=4)
        ).isoformat()
    }

    return first_body, second_body


def reserve(headers, body, key):

    request_headers = dict(headers)
    request_headers["Idempotency-Key"] = key

    return requests.post(
        f"{BASE}/reservations",
        headers=request_headers,
        json=body,
        timeout=30
    )


def get_reservations(headers):

    response = requests.get(
        f"{BASE}/reservations/me",
        headers=headers,
        timeout=10
    )

    assert response.status_code == 200, response.text

    return response.json()


# --------------------------------------------------
# 1. Personal reservation isolation
# --------------------------------------------------

def test_cross_user_reservation_isolation(isolated_item):

    first_user, second_user = login_users()
    first_body, second_body = unique_bodies(isolated_item)

    # Each user creates their own reservation.
    first = reserve(
        first_user,
        first_body,
        str(uuid.uuid4())
    )

    second = reserve(
        second_user,
        second_body,
        str(uuid.uuid4())
    )

    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text

    first_id = first.json()["id"]
    second_id = second.json()["id"]

    first_user_id = first.json()["user_id"]
    second_user_id = second.json()["user_id"]

    assert first_user_id != second_user_id

    # Retrieve each user's personal reservations.
    first_reservations = get_reservations(first_user)
    second_reservations = get_reservations(second_user)

    first_ids = {
        reservation["id"]
        for reservation in first_reservations
    }

    second_ids = {
        reservation["id"]
        for reservation in second_reservations
    }

    # Each user must receive their own reservation.
    assert first_id in first_ids
    assert second_id in second_ids

    # Neither user may receive the other's reservation.
    assert second_id not in first_ids
    assert first_id not in second_ids

    # Verify ownership of every returned reservation.
    assert all(
        reservation["user_id"] == first_user_id
        for reservation in first_reservations
    )

    assert all(
        reservation["user_id"] == second_user_id
        for reservation in second_reservations
    )

    print("\nPASS: Personal reservations are isolated by user")


# --------------------------------------------------
# 2. Per-user idempotency keys
# --------------------------------------------------

def test_idempotency_key_isolation(isolated_item):

    first_user, second_user = login_users()
    first_body, second_body = unique_bodies(isolated_item)

    # Both users intentionally use the same key.
    shared_key = str(uuid.uuid4())

    first = reserve(
        first_user,
        first_body,
        shared_key
    )

    second = reserve(
        second_user,
        second_body,
        shared_key
    )

    # Both operations must succeed independently.
    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text

    assert first.json()["id"] != second.json()["id"]
    assert first.json()["user_id"] != second.json()["user_id"]

    # Each user retries their original request.
    first_replay = reserve(
        first_user,
        first_body,
        shared_key
    )

    second_replay = reserve(
        second_user,
        second_body,
        shared_key
    )

    assert first_replay.status_code == 201
    assert second_replay.status_code == 201

    # Each user must receive their own original response.
    assert first_replay.json() == first.json()
    assert second_replay.json() == second.json()

    print("\nPASS: Idempotency keys are isolated by user")


# --------------------------------------------------
# 3. Reject cross-user response replay
# --------------------------------------------------

def test_cross_user_replay_rejected(isolated_item):

    first_user, second_user = login_users()
    first_body, _ = unique_bodies(isolated_item)

    shared_key = str(uuid.uuid4())

    first = reserve(
        first_user,
        first_body,
        shared_key
    )

    assert first.status_code == 201, first.text

    # A different user submits the exact same key
    # and reservation parameters.
    second = reserve(
        second_user,
        first_body,
        shared_key
    )

    # The second user must not receive the first user's
    # cached successful response.
    #
    # Instead, normal availability rules must apply.
    assert second.status_code == 409, second.text
    assert second.json()["detail"] == "item_unavailable"

    # The original user must still be able to replay.
    replay = reserve(
        first_user,
        first_body,
        shared_key
    )

    assert replay.status_code == 201
    assert replay.json() == first.json()

    print("\nPASS: Cross-user response replay prevented")
