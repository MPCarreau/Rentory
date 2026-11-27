"""Display failed notifications requiring human intervention."""

from app.database import connect


def check_failed_notifications():

    # Retrieve notifications that have permanently failed.
    with connect() as conn:

        rows = conn.execute(
            """
            SELECT
                id,
                reservation_id,
                payload->>'customer_email',
                attempts,
                last_error,
                created_at
            FROM outbox_events
            WHERE status = 'needs_attention'
            ORDER BY created_at ASC
            """
        ).fetchall()

    # Display a summary.
    print("\nFAILED NOTIFICATIONS")
    print("=" * 60)

    if not rows:
        print("No notifications require human intervention.")
        return

    print(f"Notifications requiring attention: {len(rows)}")

    # Display each failed notification.
    for row in rows:

        event_id = row[0]
        reservation_id = row[1]
        customer_email = row[2]
        attempts = row[3]
        last_error = row[4]
        created_at = row[5]

        print("-" * 60)
        print(f"Event ID:       {event_id}")
        print(f"Reservation ID: {reservation_id}")
        print(f"Customer email: {customer_email}")
        print(f"Attempts:       {attempts}")
        print(f"Last error:     {last_error}")
        print(f"Created at:     {created_at}")

    # Define the required human intervention.
    print("=" * 60)
    print("REQUIRED ACTION")
    print("1. Investigate the notification failure.")
    print("2. Verify whether the notification was accepted.")
    print("3. Contact the customer manually if necessary.")
    print("4. Preserve the confirmed reservation.")


if __name__ == "__main__":
    check_failed_notifications()