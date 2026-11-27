"""Independent mock email notification provider."""

import os
import json
import time
import hashlib
import sqlite3
import uuid

from contextlib import closing
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel


app = FastAPI(
    title="Mock Notification Provider",
    version="1.0.0"
)

DATABASE = os.getenv(
    "NOTIFICATION_DATABASE",
    "notifications.sqlite3"
)


# --------------------------------------------------
# Database
# --------------------------------------------------

def initialize_database():

    with closing(sqlite3.connect(DATABASE)) as conn:

        with conn:

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS notifications (
                    idempotency_key TEXT PRIMARY KEY,
                    request_hash TEXT NOT NULL,
                    notification_id TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP
                )
                """
            )


initialize_database()


# --------------------------------------------------
# Request model
# --------------------------------------------------

class NotificationRequest(BaseModel):

    reservation_id: int
    customer_email: str
    item_id: int
    start_date: str
    end_date: str


# --------------------------------------------------
# Health endpoint
# --------------------------------------------------

@app.get("/health")
def health():

    return {"status": "ok"}


# --------------------------------------------------
# Notification endpoint
# --------------------------------------------------

@app.post("/notifications", status_code=201)
def send_notification(
    body: NotificationRequest,
    idempotency_key: str | None = Header(
        default=None,
        alias="Idempotency-Key"
    )
):

    if not idempotency_key or not idempotency_key.strip():

        raise HTTPException(
            status_code=422,
            detail="idempotency_key_required"
        )

    payload = json.dumps(
        body.model_dump(),
        sort_keys=True
    )

    request_hash = hashlib.sha256(
        payload.encode("utf-8")
    ).hexdigest()

    failure_mode = os.getenv(
        "NOTIFICATION_FAILURE_MODE",
        "none"
    )

    with closing(sqlite3.connect(DATABASE)) as conn:

        with conn:

            # Serialize concurrent writes.
            conn.execute("BEGIN IMMEDIATE")

            existing = conn.execute(
                """
                SELECT request_hash, notification_id
                FROM notifications
                WHERE idempotency_key = ?
                """,
                (idempotency_key,)
            ).fetchone()

            # Replay an existing successful notification.
            if existing:

                if existing[0] != request_hash:

                    raise HTTPException(
                        status_code=422,
                        detail="idempotency_key_reuse"
                    )

                return {
                    "notification_id": existing[1],
                    "status": "accepted"
                }

            # Simulate failure before accepting the email.
            if failure_mode == "unavailable":

                raise HTTPException(
                    status_code=503,
                    detail="provider_unavailable"
                )

            notification_id = str(uuid.uuid4())

            # Record the simulated notification durably.
            conn.execute(
                """
                INSERT INTO notifications (
                    idempotency_key,
                    request_hash,
                    notification_id,
                    payload
                )
                VALUES (?, ?, ?, ?)
                """,
                (
                    idempotency_key,
                    request_hash,
                    notification_id,
                    payload
                )
            )

    # Simulate a lost or delayed response AFTER committing.
    # A retry must return the original notification.
    if failure_mode == "lost_reply":

        time.sleep(10)

    return {
        "notification_id": notification_id,
        "status": "accepted"
    }