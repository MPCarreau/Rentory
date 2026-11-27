"""Apply ordered database migrations and create demo accounts."""

import os
import bcrypt

from pathlib import Path
from dotenv import load_dotenv
from app.database import connect


load_dotenv()


# Demo customer account configuration.
demo_users = [
    (
        os.environ["TEST_BOOKER_EMAIL"],
        os.environ["TEST_BOOKER_PASSWORD"],
        "reservations:read reservations:write"
    ),
    (
        os.environ["TEST_READER_EMAIL"],
        os.environ["TEST_READER_PASSWORD"],
        "reservations:read"
    ),
    (
        os.environ["TEST_BOOKER2_EMAIL"],
        os.environ["TEST_BOOKER2_PASSWORD"],
        "reservations:read reservations:write"
    )
]


with connect() as conn:

    # Apply database migrations in numerical order.
    migrations = sorted(Path("sql").glob("*.sql"))

    for migration in migrations:

        print(f"Applying migration: {migration.name}")

        conn.execute(
            migration.read_text(encoding="utf-8")
        )

    # Create demonstration customer accounts.
    for email, password, scopes in demo_users:

        password_hash = bcrypt.hashpw(
            password.encode("utf-8"),
            bcrypt.gensalt()
        ).decode("utf-8")

        conn.execute(
            """
            INSERT INTO users (
                email,
                password_hash,
                scopes,
                role,
                company_id
            )
            VALUES (%s, %s, %s, 'customer', NULL)
            ON CONFLICT (email) DO NOTHING
            """,
            (email, password_hash, scopes)
        )

    # Retrieve the default demonstration company.
    company = conn.execute(
        """
        SELECT id
        FROM companies
        WHERE name = 'Rentory Demo Rentals'
        ORDER BY id
        LIMIT 1
        """
    ).fetchone()

    if company is None:
        raise RuntimeError("Default demo company not found")

    company_id = company[0]

    # Create demonstration rental equipment.
    conn.execute(
        """
        INSERT INTO items (
            id,
            name,
            company_id,
            active
        )
        VALUES (1, 'Camera kit', %s, TRUE)
        ON CONFLICT (id) DO NOTHING
        """,
        (company_id,)
    )

    # Synchronize the item ID sequence after inserting
    # an item with an explicitly assigned ID.
    conn.execute(
        """
        SELECT setval(
            pg_get_serial_sequence('items', 'id'),
            GREATEST(
                (SELECT MAX(id) FROM items),
                nextval(pg_get_serial_sequence('items', 'id'))
            )
        )
        """
    )


print("Database initialized successfully.")