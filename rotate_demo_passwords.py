"""Rotate demonstration account passwords without deleting user data."""

import os
import bcrypt

from dotenv import load_dotenv
from app.database import connect


load_dotenv()

accounts = ["BOOKER", "READER", "BOOKER2"]

with connect() as conn:

    for account in accounts:

        email = os.environ[f"TEST_{account}_EMAIL"]
        password = os.environ[f"TEST_{account}_PASSWORD"]

        if not password.strip():
            raise ValueError("Password cannot be empty")

        password_hash = bcrypt.hashpw(
            password.encode("utf-8"),
            bcrypt.gensalt()
        ).decode("utf-8")

        result = conn.execute(
            """
            UPDATE users
            SET password_hash = %s
            WHERE email = %s
            """,
            (password_hash, email)
        )

        if result.rowcount != 1:
            raise RuntimeError(f"Account not found: {email}")

        print(f"Password updated for {email}")

print("Password rotation completed successfully.")