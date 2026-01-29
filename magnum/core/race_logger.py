"""Simple file logger for detecting race conditions between workers."""

import logging
import threading
from pathlib import Path

# Create a dedicated logger for race condition detection
_race_logger = None
_lock = threading.Lock()


def _get_logger():
    """Get or create the race condition logger."""
    global _race_logger
    if _race_logger is None:
        with _lock:
            if _race_logger is None:
                _race_logger = logging.getLogger('race_detection')
                _race_logger.setLevel(logging.DEBUG)
                _race_logger.propagate = False  # Don't print to terminal

                # Create logs directory
                log_dir = Path(__file__).parent.parent.parent / 'logs'
                log_dir.mkdir(exist_ok=True)

                # Single log file (appends)
                log_file = log_dir / 'race_detection.log'
                handler = logging.FileHandler(log_file, encoding='utf-8')
                handler.setLevel(logging.DEBUG)

                # Format: timestamp | thread | worker_id | event
                formatter = logging.Formatter(
                    '%(asctime)s.%(msecs)03d | %(threadName)-25s | %(message)s',
                    datefmt='%Y-%m-%d %H:%M:%S'
                )
                handler.setFormatter(formatter)
                _race_logger.addHandler(handler)

    return _race_logger


def race_log(worker_id: int, event: str, lead_id: int = None, details: str = None):
    """Log a race-relevant event.

    Args:
        worker_id: The worker ID (0-based)
        event: Short event name (e.g., 'WORKER_START', 'PICK_LEAD', 'BUILD_START')
        lead_id: Optional lead ID involved
        details: Optional extra details
    """
    logger = _get_logger()

    parts = [f"W{worker_id}"]
    parts.append(f"{event:20s}")
    if lead_id is not None:
        parts.append(f"lead={lead_id}")
    if details:
        parts.append(details)

    logger.info(" | ".join(parts))
