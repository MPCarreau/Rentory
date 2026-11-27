import logging
import json
from datetime import datetime, timezone


class JSONFormatter(logging.Formatter):
    """Convert log records into structured JSON."""

    def format(self, record):

        # Build a consistent structure for every log entry.
        log_entry = {
            "timestamp": datetime.fromtimestamp(
                record.created, timezone.utc
            ).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "correlation_id": getattr(record, "correlation_id", None)
}

        # Convert the structured log into a JSON string.
        return json.dumps(log_entry)


def configure_logging():
    """Configure structured logging for Rentory."""

    # Create a handler that writes logs to the console.
    handler = logging.StreamHandler()

    # Apply the JSON formatter to the handler.
    handler.setFormatter(JSONFormatter())

    # Configure the Rentory application logger.
    logger = logging.getLogger("rentory")
    logger.setLevel(logging.INFO)

    # Prevent duplicate handlers and duplicate log entries.
    logger.handlers.clear()
    logger.addHandler(handler)
    logger.propagate = False

    return logger