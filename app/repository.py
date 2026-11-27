"""Database operations; caller owns transaction and locking order."""

import json


# --------------------------------------------------
# User operations
# --------------------------------------------------

def find_user_by_email(conn, email):
    row = conn.execute(
        """SELECT id, email, password_hash, scopes
           FROM users WHERE email = %s""",
        (email,),
    ).fetchone()

    return dict(zip(
        ("id", "email", "password_hash", "scopes"), row
    )) if row else None


# --------------------------------------------------
# Equipment operations
# --------------------------------------------------

def list_items(conn):
    rows = conn.execute(
        "SELECT id, name FROM items ORDER BY id"
    ).fetchall()

    return [{"id": r[0], "name": r[1]} for r in rows]


def lock_item(conn, item_id):
    # Acquire a pessimistic row lock to prevent
    # concurrent reservations of the same equipment.
    return conn.execute(
        "SELECT id FROM items WHERE id = %s FOR UPDATE",
        (item_id,),
    ).fetchone()


# --------------------------------------------------
# Reservation operations
# --------------------------------------------------

def confirmed_reservations(conn, item_id):
    # Retrieve confirmed reservations for domain-level
    # availability and date overlap validation.
    rows = conn.execute(
        """SELECT start_date, end_date
           FROM reservations
           WHERE item_id = %s AND status = 'confirmed'""",
        (item_id,),
    ).fetchall()

    return [
        {"start_date": row[0], "end_date": row[1]}
        for row in rows
    ]


def create_reservation(
    conn, user_id, item_id, start_date, end_date, notes=None
):
    # Insert a new reservation into the database.
    # The optional notes field defaults to NULL when not provided.
    row = conn.execute(
        """
        INSERT INTO reservations (
            user_id, item_id, start_date, end_date, notes
        )
        VALUES (%s, %s, %s, %s, %s)
        RETURNING id, user_id, item_id,
                  start_date, end_date, status, notes
        """,
        (user_id, item_id, start_date, end_date, notes)
    ).fetchone()

    # Convert the returned database row into a dictionary.
    return dict(zip(
        ("id", "user_id", "item_id",
         "start_date", "end_date", "status", "notes"),
        row
    ))

def user_reservations(conn, user_id):

    # Retrieve only reservations belonging to the authenticated user.
    # Filtering by user_id prevents access to other users' reservations.
    rows = conn.execute(
        """
        SELECT id, user_id, item_id,
               start_date, end_date, status, notes
        FROM reservations
        WHERE user_id = %s
        ORDER BY id
        """,
        (user_id,)
    ).fetchall()

    # Define the field names corresponding to the selected columns.
    fields = (
        "id", "user_id", "item_id",
        "start_date", "end_date", "status", "notes"
    )

    # Convert each database row into a reservation dictionary.
    return [dict(zip(fields, row)) for row in rows]


# --------------------------------------------------
# Idempotency operations
# --------------------------------------------------

def register_idempotency_key(conn, user_id, key, request_hash):
    # Register a new idempotency key.
    #
    # If the key already exists and is at least 24 hours old,
    # reset its request hash, response and creation timestamp.
    #
    # If the existing key has not expired, leave it unchanged.
    #
    # PostgreSQL performs the expiration check and registration
    # atomically, protecting against concurrent key reuse.

    row = conn.execute(
        """INSERT INTO reservation_idempotency
           (user_id, idempotency_key, request_hash)
           VALUES (%s, %s, %s)

           ON CONFLICT (user_id, idempotency_key)
           DO UPDATE SET
               request_hash = EXCLUDED.request_hash,
               response_body = NULL,
               created_at = NOW()

           WHERE reservation_idempotency.created_at
                 <= NOW() - INTERVAL '24 hours'

           RETURNING idempotency_key""",
        (user_id, key, request_hash),
    ).fetchone()

    # True: a new or expired key was registered.
    # False: an existing, unexpired key was found.
    return row is not None


def get_idempotency_record(conn, user_id, key):
    # Retrieve the original request hash and stored response.
    # Keys are scoped to individual authenticated users.
    row = conn.execute(
        """SELECT request_hash, response_body
           FROM reservation_idempotency
           WHERE user_id = %s AND idempotency_key = %s""",
        (user_id, key),
    ).fetchone()

    if row is None:
        return None

    return {
        "request_hash": row[0],
        "response_body": row[1],
    }


def save_idempotency_response(conn, user_id, key, response):
    # Store the successful reservation response as JSONB.
    # Refresh the timestamp so the retention period begins
    # when the successful response is stored.
    #
    # This operation belongs to the same transaction as
    # reservation creation, ensuring atomic persistence.
    conn.execute(
        """UPDATE reservation_idempotency
           SET response_body = %s::jsonb,
               created_at = clock_timestamp()
           WHERE user_id = %s AND idempotency_key = %s""",
        (json.dumps(response, default=str), user_id, key),
    )

def find_user_email(conn, user_id):
    """Retrieve the email address of the reservation owner."""

    row = conn.execute(
    "SELECT email FROM users WHERE id = %s",
    (user_id,)
    ).fetchone()

    return row[0] if row else None


def create_outbox_event(conn, reservation_id, payload):
    """Store a pending reservation confirmation notification."""

    idempotency_key = f"reservation-confirmation-{reservation_id}"

    conn.execute(
        """
        INSERT INTO outbox_events (
            reservation_id,
            event_type,
            payload,
            idempotency_key
        )
        VALUES (%s, %s, %s::jsonb, %s)
        """,
        (
            reservation_id,
            "reservation_confirmation",
            json.dumps(payload, default=str),
            idempotency_key
        )
    )

def claim_outbox_event(conn, max_attempts, lease_seconds):
    """Claim one available event for processing."""

    # Flag abandoned tasks that have exhausted their attempts.
    conn.execute(
        """
        UPDATE outbox_events
        SET status = 'needs_attention',
            locked_until = NULL,
            last_error = 'Processing attempts exhausted'
        WHERE status = 'processing'
          AND locked_until <= NOW()
          AND attempts >= %s
        """,
        (max_attempts,)
    )

    row = conn.execute(
        """
        WITH candidate AS (
            SELECT id
            FROM outbox_events
            WHERE attempts < %s
              AND (
                  (
                      status = 'pending'
                      AND next_attempt_at <= NOW()
                  )
                  OR
                  (
                      status = 'processing'
                      AND locked_until <= NOW()
                  )
              )
            ORDER BY next_attempt_at, id
            FOR UPDATE SKIP LOCKED
            LIMIT 1
        )
        UPDATE outbox_events AS event
        SET status = 'processing',
            attempts = event.attempts + 1,
            locked_until = NOW() + (%s * INTERVAL '1 second')
        FROM candidate
        WHERE event.id = candidate.id
        RETURNING event.id,
                  event.payload,
                  event.idempotency_key,
                  event.attempts
        """,
        (max_attempts, lease_seconds)
    ).fetchone()

    if row is None:
        return None

    return dict(zip(
        ("id", "payload", "idempotency_key", "attempts"),
        row
    ))


def complete_outbox_event(conn, event_id, attempt):
    """Mark a successfully accepted notification as completed."""

    conn.execute(
        """
        UPDATE outbox_events
        SET status = 'completed',
            processed_at = NOW(),
            locked_until = NULL,
            last_error = NULL
        WHERE id = %s
          AND status = 'processing'
          AND attempts = %s
        """,
        (event_id, attempt)
    )


def retry_outbox_event(conn, event_id, attempt, delay, error):
    """Schedule another notification attempt."""

    conn.execute(
        """
        UPDATE outbox_events
        SET status = 'pending',
            next_attempt_at = NOW() + (%s * INTERVAL '1 second'),
            last_error = %s,
            locked_until = NULL
        WHERE id = %s
          AND status = 'processing'
          AND attempts = %s
        """,
        (delay, error, event_id, attempt)
    )


def fail_outbox_event(conn, event_id, attempt, error):
    """Flag a notification for human intervention."""

    conn.execute(
        """
        UPDATE outbox_events
        SET status = 'needs_attention',
            last_error = %s,
            locked_until = NULL
        WHERE id = %s
          AND status = 'processing'
          AND attempts = %s
        """,
        (error, event_id, attempt)
    )