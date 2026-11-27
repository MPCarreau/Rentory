"""Apply ordered database migrations and create demo users."""

import bcrypt
from pathlib import Path
from app.database import connect

with connect() as conn:

    # Apply SQL migrations in alphabetical order.
    migrations = sorted(Path("sql").glob("*.sql"))

    for migration in migrations:
        print(f"Applying migration: {migration.name}")
        conn.execute(migration.read_text(encoding="utf-8"))

    # Create demo users.
    for email, password, scopes in [
        ("booker@rentory.test", "DemoBooker123!",
        "reservations:read reservations:write"),

        ("reader@rentory.test", "DemoReader123!",
        "reservations:read"),

        ("booker2@rentory.test", "DemoBooker456!",
        "reservations:read reservations:write"),
]:
        password_hash = bcrypt.hashpw(
            password.encode(), bcrypt.gensalt()
        ).decode()

        conn.execute(
            """INSERT INTO users (email, password_hash, scopes)
               VALUES (%s, %s, %s)
               ON CONFLICT (email) DO NOTHING""",
            (email, password_hash, scopes),
        )

    # Create demo equipment.
    conn.execute(
        """INSERT INTO items (id, name)
           VALUES (1, 'Camera kit')
           ON CONFLICT (id) DO NOTHING"""
    )

print("Database initialized. Demo accounts are listed in README.md")