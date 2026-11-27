"""Database operations; caller owns transaction and locking order."""

import json


# --------------------------------------------------
# User operations
# --------------------------------------------------

def find_user_by_email(conn, email):
    """Retrieve a user and their authentication information."""

    row = conn.execute(
        """
        SELECT id, email, password_hash, scopes,
               role, company_id
        FROM users
        WHERE email = %s
        """,
        (email,)
    ).fetchone()

    return dict(zip(
        ("id", "email", "password_hash", "scopes",
         "role", "company_id"),
        row
    )) if row else None


def find_user_by_id(conn, user_id):
    """Retrieve the current account role and company affiliation."""

    row = conn.execute(
        """
        SELECT id, email, scopes, role, company_id
        FROM users
        WHERE id = %s
        """,
        (user_id,)
    ).fetchone()

    return dict(zip(
        ("id", "email", "scopes", "role", "company_id"),
        row
    )) if row else None


def create_user(
    conn, email, password_hash, scopes,
    role="customer", company_id=None
):
    """Create a customer or company administrator account."""

    row = conn.execute(
        """
        INSERT INTO users (
            email,
            password_hash,
            scopes,
            role,
            company_id
        )
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (email) DO NOTHING
        RETURNING id, email, role, company_id
        """,
        (email, password_hash, scopes, role, company_id)
    ).fetchone()

    # A missing row indicates that the email is already registered.
    return dict(zip(
        ("id", "email", "role", "company_id"),
        row
    )) if row else None


def find_user_email(conn, user_id):
    """Retrieve the email address of the reservation owner."""

    row = conn.execute(
        "SELECT email FROM users WHERE id = %s",
        (user_id,)
    ).fetchone()

    return row[0] if row else None


# --------------------------------------------------
# Company operations
# --------------------------------------------------

def create_company(conn, name):
    """Register a new rental company."""

    row = conn.execute(
        """
        INSERT INTO companies (name)
        VALUES (%s)
        RETURNING id, name
        """,
        (name,)
    ).fetchone()

    return dict(zip(("id", "name"), row))


def list_companies(conn):
    """Retrieve all registered rental companies."""

    rows = conn.execute(
        """
        SELECT id, name
        FROM companies
        ORDER BY id
        """
    ).fetchall()

    return [
        dict(zip(("id", "name"), row))
        for row in rows
    ]


def find_company(conn, company_id):
    """Retrieve a specific rental company."""

    row = conn.execute(
        """
        SELECT id, name
        FROM companies
        WHERE id = %s
        """,
        (company_id,)
    ).fetchone()

    return dict(zip(
        ("id", "name"), row
    )) if row else None


# --------------------------------------------------
# Equipment operations
# --------------------------------------------------

def list_items(conn):
    """Retrieve active equipment across all companies."""

    rows = conn.execute(
        """
        SELECT id, name
        FROM items
        WHERE active = TRUE
        ORDER BY id
        """
    ).fetchall()

    # Preserve the existing response structure
    # for backward compatibility.
    return [
        {"id": row[0], "name": row[1]}
        for row in rows
    ]


def list_company_items(conn, company_id):
    """Retrieve a company's publicly available inventory."""

    rows = conn.execute(
        """
        SELECT id, name, company_id, active
        FROM items
        WHERE company_id = %s
          AND active = TRUE
        ORDER BY id
        """,
        (company_id,)
    ).fetchall()

    fields = ("id", "name", "company_id", "active")

    return [dict(zip(fields, row)) for row in rows]


def list_admin_items(conn, company_id):
    """Retrieve all inventory belonging to an administrator's company."""

    # Include inactive equipment so administrators
    # can manage and reactivate it.
    rows = conn.execute(
        """
        SELECT id, name, company_id, active
        FROM items
        WHERE company_id = %s
        ORDER BY id
        """,
        (company_id,)
    ).fetchall()

    fields = ("id", "name", "company_id", "active")

    return [dict(zip(fields, row)) for row in rows]


def create_item(conn, company_id, name):
    """Add equipment to a company's inventory."""

    row = conn.execute(
        """
        INSERT INTO items (
            name,
            company_id,
            active
        )
        VALUES (%s, %s, TRUE)
        RETURNING id, name, company_id, active
        """,
        (name, company_id)
    ).fetchone()

    return dict(zip(
        ("id", "name", "company_id", "active"),
        row
    ))


def update_item(
    conn, company_id, item_id,
    name=None, active=None
):
    """Modify equipment belonging to the specified company."""

    # Filtering by company_id prevents administrators
    # from modifying equipment owned by another company.
    #
    # COALESCE preserves existing values when a field
    # has not been supplied.
    #
    # PostgreSQL acquires a row lock during the update,
    # coordinating inventory changes with reservations.

    row = conn.execute(
        """
        UPDATE items
        SET name = COALESCE(%s, name),
            active = COALESCE(%s, active)
        WHERE id = %s
          AND company_id = %s
        RETURNING id, name, company_id, active
        """,
        (name, active, item_id, company_id)
    ).fetchone()

    return dict(zip(
        ("id", "name", "company_id", "active"),
        row
    )) if row else None


def lock_item(conn, item_id):
    """Acquire a pessimistic lock on an inventory item."""

    # Lock the equipment row to coordinate reservation
    # creation, cancellation and inventory modifications.
    return conn.execute(
        """
        SELECT id, active, company_id
        FROM items
        WHERE id = %s
        FOR UPDATE
        """,
        (item_id,)
    ).fetchone()


# --------------------------------------------------
# Reservation operations
# --------------------------------------------------

def confirmed_reservations(conn, item_id):
    """Retrieve confirmed reservations for overlap validation."""

    # Cancelled reservations do not affect availability.
    rows = conn.execute(
        """
        SELECT start_date, end_date
        FROM reservations
        WHERE item_id = %s
          AND status = 'confirmed'
        """,
        (item_id,)
    ).fetchall()

    return [
        {"start_date": row[0], "end_date": row[1]}
        for row in rows
    ]


def create_reservation(
    conn, user_id, item_id, start_date, end_date, notes=None
):
    """Insert a new reservation into the database."""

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

    return dict(zip(
        ("id", "user_id", "item_id",
         "start_date", "end_date", "status", "notes"),
        row
    ))


def user_reservations(conn, user_id):
    """Retrieve reservations belonging to the authenticated user."""

    # Return both confirmed and cancelled reservations.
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

    fields = (
        "id", "user_id", "item_id",
        "start_date", "end_date", "status", "notes"
    )

    return [dict(zip(fields, row)) for row in rows]


def company_reservations(conn, company_id):
    """Retrieve reservations associated with a company's inventory."""

    # Join reservations with items to determine
    # which company owns the reserved equipment.
    #
    # Filtering by company_id enforces tenant isolation.
    rows = conn.execute(
        """
        SELECT r.id, r.user_id, r.item_id,
               r.start_date, r.end_date,
               r.status, r.notes
        FROM reservations AS r
        JOIN items AS i
            ON r.item_id = i.id
        WHERE i.company_id = %s
        ORDER BY r.id
        """,
        (company_id,)
    ).fetchall()

    fields = (
        "id", "user_id", "item_id",
        "start_date", "end_date", "status", "notes"
    )

    return [dict(zip(fields, row)) for row in rows]


def find_reservation(conn, reservation_id, user_id):
    """Retrieve a reservation belonging to a specific customer."""

    # Filtering by user_id prevents customers from
    # accessing another customer's reservation.
    row = conn.execute(
        """
        SELECT id, user_id, item_id,
               start_date, end_date, status, notes
        FROM reservations
        WHERE id = %s
          AND user_id = %s
        """,
        (reservation_id, user_id)
    ).fetchone()

    fields = (
        "id", "user_id", "item_id",
        "start_date", "end_date", "status", "notes"
    )

    return dict(zip(fields, row)) if row else None


def cancel_reservation(conn, reservation_id, user_id):
    """Change an eligible reservation's status to cancelled."""

    # The caller must acquire the corresponding item lock
    # before invoking this operation.
    #
    # The ownership, status and start-date conditions
    # provide additional database-level protection.
    #
    # Preserve the reservation instead of deleting it.

    row = conn.execute(
        """
        UPDATE reservations
        SET status = 'cancelled'
        WHERE id = %s
          AND user_id = %s
          AND status = 'confirmed'
          AND start_date > CURRENT_DATE
        RETURNING id, user_id, item_id,
                  start_date, end_date, status, notes
        """,
        (reservation_id, user_id)
    ).fetchone()

    fields = (
        "id", "user_id", "item_id",
        "start_date", "end_date", "status", "notes"
    )

    return dict(zip(fields, row)) if row else None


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


# --------------------------------------------------
# Transactional outbox operations
# --------------------------------------------------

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
    
def get_item_availability(conn, item_id):
    """
    Retrieve confirmed reservation periods for active equipment.

    Returns None if the equipment does not exist or is inactive.

    Only rental dates are returned to protect customer privacy.
    Cancelled reservations do not block availability.
    """

    rows = conn.execute(
        """
        SELECT i.id, r.start_date, r.end_date
        FROM items i
        LEFT JOIN reservations r
            ON r.item_id = i.id
            AND r.status = 'confirmed'
        WHERE i.id = %s
            AND i.active = TRUE
        ORDER BY r.start_date, r.end_date
        """,
        (item_id,)
    ).fetchall()

    # Equipment does not exist or is inactive.
    if not rows:
        return None

    # Collect confirmed rental periods.
    reserved_periods = [
        {
            "start_date": row[1],
            "end_date": row[2]
        }
        for row in rows
        if row[1] is not None
    ]

    return {
        "item_id": item_id,
        "reserved_periods": reserved_periods
    }