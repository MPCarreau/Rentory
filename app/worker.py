"""Background worker for asynchronous notification processing."""

import os
import time

from dotenv import load_dotenv

from app.database import connect
from app import repository, notification_client


load_dotenv()


MAX_ATTEMPTS = int(
    os.getenv("NOTIFICATION_MAX_ATTEMPTS", "5")
)

BASE_DELAY = int(
    os.getenv("NOTIFICATION_RETRY_DELAY", "2")
)

POLL_INTERVAL = float(
    os.getenv("WORKER_POLL_INTERVAL", "1")
)

LEASE_SECONDS = int(
    os.getenv("WORKER_LEASE_SECONDS", "30")
)


def process_one_event():
    """Claim and process one notification event."""

    # 1. Claim a task in a short database transaction.
    with connect() as conn:

        event = repository.claim_outbox_event(
            conn,
            MAX_ATTEMPTS,
            LEASE_SECONDS
        )

    # The transaction is now committed.
    # No database row lock is held during the HTTP request.

    if event is None:
        return False

    event_id = event["id"]
    attempt = event["attempts"]

    print(
        f"Processing event {event_id}, "
        f"attempt {attempt}",
        flush=True
    )

    try:

        # 2. Contact the foreign notification service.
        notification_client.send_notification(
            event["payload"],
            event["idempotency_key"]
        )

    except notification_client.TemporaryNotificationError as exc:

        # 3. Retry temporary failures.
        with connect() as conn:

            if attempt >= MAX_ATTEMPTS:

                repository.fail_outbox_event(
                    conn,
                    event_id,
                    attempt,
                    str(exc)
                )

                print(
                    f"Event {event_id} needs attention",
                    flush=True
                )

            else:

                # Exponential backoff.
                delay = BASE_DELAY * (2 ** (attempt - 1))

                repository.retry_outbox_event(
                    conn,
                    event_id,
                    attempt,
                    delay,
                    str(exc)
                )

                print(
                    f"Event {event_id} retry in {delay}s",
                    flush=True
                )

    except notification_client.PermanentNotificationError as exc:

        # 4. Permanent failures require human intervention.
        with connect() as conn:

            repository.fail_outbox_event(
                conn,
                event_id,
                attempt,
                str(exc)
            )

        print(
            f"Event {event_id} permanently failed",
            flush=True
        )

    else:

        # 5. Mark the notification as completed.
        with connect() as conn:

            repository.complete_outbox_event(
                conn,
                event_id,
                attempt
            )

        print(
            f"Event {event_id} completed",
            flush=True
        )

    return True


def run():
    """Continuously poll the outbox for pending tasks."""

    print("Rentory notification worker started", flush=True)

    while True:

        try:

            processed = process_one_event()

            if not processed:
                time.sleep(POLL_INTERVAL)

        except Exception as exc:

            print(
                f"Worker error: {type(exc).__name__}",
                flush=True
            )

            time.sleep(POLL_INTERVAL)


if __name__ == "__main__":

    try:
        run()

    except KeyboardInterrupt:
        print("\nWorker stopped")