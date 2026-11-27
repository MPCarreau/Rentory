"""Foreign integration tests. Run against a disposable Rentory development DB.
Keep the API running on port 8000; stop all background workers first.
The tests start an isolated mock provider and drive the real worker one step at a time.
"""
import os
import socket
import sqlite3
import subprocess
import sys
import time
import uuid
from datetime import date, timedelta
from pathlib import Path

import pytest
import requests

from app import repository, worker, notification_client
from app.database import connect

from dotenv import load_dotenv

load_dotenv()

BASE = 'http://127.0.0.1:8000'
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def provider(tmp_path, monkeypatch):
    """Start a separate HTTP provider with a fresh, persistent test database."""
    database = tmp_path / 'notifications.sqlite3'
    process = None
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    url = f'http://127.0.0.1:{port}'
    monkeypatch.setattr(notification_client, 'PROVIDER_URL', url)
    monkeypatch.setattr(notification_client, 'TIMEOUT', 3)
    monkeypatch.setattr(worker, 'MAX_ATTEMPTS', 5)
    monkeypatch.setattr(worker, 'BASE_DELAY', 2)
    monkeypatch.setattr(worker, 'LEASE_SECONDS', 30)

    def stop():
        nonlocal process
        if process is not None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
            process = None

    def start(mode='none'):
        nonlocal process
        stop()
        env = dict(os.environ, NOTIFICATION_DATABASE=str(database),
                   NOTIFICATION_FAILURE_MODE=mode)
        process = subprocess.Popen(
            [sys.executable, '-m', 'uvicorn', 'notification_provider:app',
             '--host', '127.0.0.1', '--port', str(port)],
            cwd=ROOT, env=env, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if process.poll() is not None:
                pytest.fail('Test notification provider exited during startup')
            try:
                if requests.get(url + '/health', timeout=0.5).status_code == 200:
                    return
            except requests.RequestException:
                pass
            time.sleep(0.1)
        pytest.fail('Test notification provider did not become ready')

    def count(key):
        with sqlite3.connect(database) as conn:
            return conn.execute('SELECT COUNT(*) FROM notifications WHERE idempotency_key = ?', (key,)).fetchone()[0]

    try:
        yield start, count
    finally:
        stop()


@pytest.fixture
def booking(monkeypatch):
    """Create a real reservation; isolate worker claims to its event only."""
    login = requests.post(BASE + '/auth/login', json={
        'email': os.environ["TEST_BOOKER_EMAIL"], 'password': os.environ["TEST_BOOKER_PASSWORD"]}, timeout=10)
    assert login.status_code == 200, login.text
    token = login.json()['access_token']
    key = str(uuid.uuid4())
    headers = {'Authorization': f'Bearer {token}', 'Idempotency-Key': key}
    # Retry random dates if earlier development tests occupied them.
    for _ in range(20):
        start = date(2030, 1, 1) + timedelta(days=uuid.uuid4().int % 100000)
        response = requests.post(BASE + '/reservations', headers=headers, json={
            'item_id': 1, 'start_date': start.isoformat(),
            'end_date': (start + timedelta(days=2)).isoformat()}, timeout=15)
        if response.status_code != 409:
            break
    assert response.status_code == 201, response.text
    reservation_id = response.json()['id']
    with connect() as conn:
        row = conn.execute('SELECT id, idempotency_key FROM outbox_events WHERE reservation_id = %s', (reservation_id,)).fetchone()
    assert row is not None
    event_id, notification_key = row

    # Use the production claim function unchanged, but restrict its SQL to
    # this test event via a connection wrapper. Other pending events are untouched.
    class ScopedConnection:
        def __init__(self, conn):
            self.conn = conn
        def execute(self, sql, params=()):
            if "WHERE status = 'processing'" in sql:
                sql = sql.replace("WHERE status = 'processing'", "WHERE id = %s AND status = 'processing'", 1)
                params = (event_id, *params)
            elif 'WHERE attempts < %s' in sql:
                sql = sql.replace('WHERE attempts < %s', 'WHERE id = %s AND attempts < %s', 1)
                params = (event_id, *params)
            else:
                raise AssertionError('Production claim SQL changed; update test isolation')
            return self.conn.execute(sql, params)

    original_claim = repository.claim_outbox_event
    def scoped_claim(conn, max_attempts, lease_seconds):
        return original_claim(ScopedConnection(conn), max_attempts, lease_seconds)
    monkeypatch.setattr(repository, 'claim_outbox_event', scoped_claim)

    def state():
        with connect() as conn:
            return conn.execute('''SELECT o.status, o.attempts, o.last_error, r.status,
                EXTRACT(EPOCH FROM (o.next_attempt_at - NOW()))
                FROM outbox_events o JOIN reservations r ON r.id = o.reservation_id
                WHERE o.id = %s''', (event_id,)).fetchone()

    def due():
        # Advance the scheduled retry without waiting through every backoff.
        with connect() as conn:
            conn.execute("UPDATE outbox_events SET next_attempt_at = NOW() WHERE id = %s AND status = 'pending'", (event_id,))

    try:
        yield event_id, notification_key, state, due
    finally:
        with connect() as conn:
            conn.execute('DELETE FROM outbox_events WHERE id = %s', (event_id,))
            conn.execute('DELETE FROM reservation_idempotency WHERE user_id = %s AND idempotency_key = %s', (response.json()['user_id'], key))
            conn.execute('DELETE FROM reservations WHERE id = %s', (reservation_id,))


def test_success(provider, booking):
    start, count = provider
    _, key, state, _ = booking
    start()
    assert worker.process_one_event()
    assert state()[:4] == ('completed', 1, None, 'confirmed')
    assert count(key) == 1


def test_lost_reply(provider, booking):
    start, count = provider
    _, key, state, due = booking
    start('lost_reply')
    assert worker.process_one_event()
    assert state()[:2] == ('pending', 1)
    assert count(key) == 1
    due()
    assert worker.process_one_event()
    assert state()[:4] == ('completed', 2, None, 'confirmed')
    assert count(key) == 1
    print('Lost response: two attempts, one accepted notification')


def test_temporary_unavailability(provider, booking):
    start, count = provider
    _, key, state, due = booking
    start('unavailable')
    assert worker.process_one_event()
    assert state()[:4] == ('pending', 1, 'Provider returned 503', 'confirmed')
    assert count(key) == 0
    start('none')
    due()
    assert worker.process_one_event()
    assert state()[:4] == ('completed', 2, None, 'confirmed')
    assert count(key) == 1


def test_exhausted_retries(provider, booking):
    start, count = provider
    _, key, state, due = booking
    start('unavailable')
    for attempt in range(1, 6):
        assert worker.process_one_event()
        status, attempts, error, reservation_status, remaining = state()
        assert attempts == attempt
        assert reservation_status == 'confirmed'
        assert error == 'Provider returned 503'
        if attempt < 5:
            assert status == 'pending'
            expected = 2 ** attempt
            assert 0 < float(remaining) <= expected
            due()
        else:
            assert status == 'needs_attention'
    assert not worker.process_one_event()
    assert count(key) == 0


def test_pending_task_recovery(provider, booking):
    start, count = provider
    _, key, state, _ = booking
    assert state()[:2] == ('pending', 0)
    # No worker was running when the API committed the reservation.
    start()
    assert worker.process_one_event()
    assert state()[:4] == ('completed', 1, None, 'confirmed')
    assert count(key) == 1


def test_expired_processing_lease(provider, booking):
    start, count = provider
    event_id, key, state, _ = booking
    start()
    with connect() as conn:
        event = repository.claim_outbox_event(conn, 5, 30)
        assert event['id'] == event_id
    assert state()[:2] == ('processing', 1)
    assert not worker.process_one_event()
    with connect() as conn:
        conn.execute("UPDATE outbox_events SET locked_until = NOW() - INTERVAL '1 second' WHERE id = %s", (event_id,))
    assert worker.process_one_event()
    assert state()[:4] == ('completed', 2, None, 'confirmed')
    assert count(key) == 1
