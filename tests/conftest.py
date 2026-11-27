"""Shared fixtures for isolated integration tests."""

import uuid

import pytest

from app.database import connect


@pytest.fixture
def isolated_item():
    """
    Create a temporary company and equipment item for a test.

    Each test receives its own equipment, preventing conflicts
    with existing reservations or other automated tests.

    All associated records are removed after the test.
    """

    unique_name = f"Test-{uuid.uuid4().hex}"

    # Create isolated test data.
    with connect() as conn:

        company_id = conn.execute(
            """
            INSERT INTO companies (name)
            VALUES (%s)
            RETURNING id
            """,
            (unique_name,)
        ).fetchone()[0]

        item_id = conn.execute(
            """
            INSERT INTO items (name, company_id, active)
            VALUES (%s, %s, TRUE)
            RETURNING id
            """,
            (unique_name, company_id)
        ).fetchone()[0]

    try:

        # Provide the equipment ID to the test.
        yield item_id

    finally:

        # Clean up even if the test fails.
        with connect() as conn:

            # Remove notification events.
            conn.execute(
                """
                DELETE FROM outbox_events
                WHERE reservation_id IN (
                    SELECT id
                    FROM reservations
                    WHERE item_id = %s
                )
                """,
                (item_id,)
            )

            # Remove cached idempotency responses
            # associated with this temporary item.
            conn.execute(
                """
                DELETE FROM reservation_idempotency
                WHERE response_body->>'item_id' = %s
                """,
                (str(item_id),)
            )

            # Remove reservations.
            conn.execute(
                """
                DELETE FROM reservations
                WHERE item_id = %s
                """,
                (item_id,)
            )

            # Remove temporary equipment.
            conn.execute(
                """
                DELETE FROM items
                WHERE id = %s
                """,
                (item_id,)
            )

            # Remove temporary company.
            conn.execute(
                """
                DELETE FROM companies
                WHERE id = %s
                """,
                (company_id,)
            )