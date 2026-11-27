"""Apply ordered database migrations and create demo users."""

import os
import bcrypt

from pathlib import Path
from dotenv import load_dotenv
from app.database import connect


load_dotenv()


# Demo account configuration.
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

    # Create demonstration accounts.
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
                scopes
            )
            VALUES (%s, %s, %s)
            ON CONFLICT (email) DO NOTHING
            """,
            (email, password_hash, scopes)
        )

    # Create demonstration rental equipment.
    conn.execute(
        """
        INSERT INTO items (id, name)
        VALUES (1, 'Camera kit')
        ON CONFLICT (id) DO NOTHING
        """
    )


print("Database initialized successfully.")