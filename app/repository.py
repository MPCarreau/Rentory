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


def create_reservation(conn, user_id, item_id, start_date, end_date):
    # Insert a reservation within the caller's transaction.
    row = conn.execute(
        """INSERT INTO reservations
           (user_id, item_id, start_date, end_date)
           VALUES (%s, %s, %s, %s)
           RETURNING id, user_id, item_id,
                     start_date, end_date, status""",
        (user_id, item_id, start_date, end_date),
    ).fetchone()

    return dict(zip(
        ("id", "user_id", "item_id",
         "start_date", "end_date", "status"),
        row
    ))


def user_reservations(conn, user_id):
    # Restrict retrieved reservations to the specified user.
    rows = conn.execute(
        """SELECT id, user_id, item_id,
                  start_date, end_date, status
           FROM reservations
           WHERE user_id = %s
           ORDER BY id""",
        (user_id,),
    ).fetchall()

    fields = (
        "id", "user_id", "item_id",
        "start_date", "end_date", "status"
    )

    return [dict(zip(fields, r)) for r in rows]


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