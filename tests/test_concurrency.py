"""Live-server concurrency test: 10 competing bookings; exactly one wins."""

import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import requests

import os
from dotenv import load_dotenv

load_dotenv()

BASE = "http://127.0.0.1:8000"


def test_concurrent_reservations():
    # Authenticate as a user allowed to create reservations.
    login = requests.post(
        f"{BASE}/auth/login",
        json={"email": os.environ["TEST_BOOKER_EMAIL"], "password": os.environ["TEST_BOOKER_PASSWORD"]},
        timeout=10
    )
    login.raise_for_status()
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    # Randomize the date range to reduce interference from previous runs.
    offset = uuid.uuid4().int % 100000
    start = date(2030, 1, 1) + timedelta(days=offset)
    body = {
        "item_id": 1,
        "start_date": start.isoformat(),
        "end_date": (start + timedelta(days=2)).isoformat()
    }

    def attempt(_):
        # Each competing booking has its own key. Do not mutate shared headers.
        attempt_headers = {**headers, "Idempotency-Key": str(uuid.uuid4())}
        response = requests.post(
            f"{BASE}/reservations", json=body,
            headers=attempt_headers, timeout=30
        )
        return response.status_code, response.json()

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(attempt, range(10)))

    successes = sum(code == 201 for code, _ in results)
    conflicts = sum(
        code == 409 and payload.get("detail") == "item_unavailable"
        for code, payload in results
    )
    print(f"\nConcurrent requests: 10 | Successful: {successes} | Conflicts: {conflicts}")
    assert successes == 1, f"Expected 1 successful reservation: {results}"
    assert conflicts == 9, f"Expected 9 conflicts: {results}"
    print("PASS: No double booking")
