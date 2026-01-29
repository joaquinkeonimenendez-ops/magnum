"""Background worker manager for buffer systems."""

import threading
import time
from typing import Dict, Optional, Callable
import logging

logger = logging.getLogger(__name__)


class WorkerManager:
    """Manages background worker threads for demo and template buffers."""

    def __init__(self):
        self.workers: Dict[str, threading.Thread] = {}
        self.stop_events: Dict[str, threading.Event] = {}
        self._lock = threading.Lock()

    def start_worker(
        self,
        name: str,
        target: Callable,
        args: tuple = (),
        kwargs: dict = None
    ) -> bool:
        """Start a background worker thread."""
        kwargs = kwargs or {}

        with self._lock:
            if name in self.workers and self.workers[name].is_alive():
                logger.warning(f"Worker {name} is already running")
                return False

            stop_event = threading.Event()
            self.stop_events[name] = stop_event

            # Add stop_event to kwargs
            kwargs['stop_event'] = stop_event

            thread = threading.Thread(
                target=target,
                args=args,
                kwargs=kwargs,
                daemon=True,
                name=f"worker-{name}"
            )
            thread.start()
            self.workers[name] = thread

            logger.info(f"Started worker: {name}")
            return True

    def stop_worker(self, name: str, timeout: float = 5.0) -> bool:
        """Stop a specific worker thread."""
        with self._lock:
            if name not in self.stop_events:
                return False

            self.stop_events[name].set()

            if name in self.workers:
                self.workers[name].join(timeout=timeout)
                if self.workers[name].is_alive():
                    logger.warning(f"Worker {name} did not stop gracefully")
                    return False

            logger.info(f"Stopped worker: {name}")
            return True

    def stop_all(self, timeout: float = 5.0) -> None:
        """Stop all worker threads."""
        with self._lock:
            # Signal all workers to stop
            for name, event in self.stop_events.items():
                event.set()

            # Wait for all workers
            for name, thread in self.workers.items():
                thread.join(timeout=timeout)
                if thread.is_alive():
                    logger.warning(f"Worker {name} did not stop gracefully")

            self.workers.clear()
            self.stop_events.clear()
            logger.info("All workers stopped")

    def is_running(self, name: str) -> bool:
        """Check if a worker is running."""
        with self._lock:
            return name in self.workers and self.workers[name].is_alive()

    def get_status(self) -> Dict[str, bool]:
        """Get status of all workers."""
        with self._lock:
            return {name: thread.is_alive() for name, thread in self.workers.items()}
