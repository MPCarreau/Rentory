import os
import psycopg
from dotenv import load_dotenv

load_dotenv()


def connect():
    """Establish a connection to the PostgreSQL database."""

    url = os.getenv("DATABASE_URL")

    # Ensure the database connection is configured.
    if not url:
        raise RuntimeError("Set DATABASE_URL in .env")

    # Limit the connection attempt to 3 seconds per host.
    return psycopg.connect(url, connect_timeout=3)