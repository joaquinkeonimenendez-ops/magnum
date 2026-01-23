"""Process manager for tracking and terminating Claude subprocesses."""

import atexit
import logging
import subprocess
import threading
import sys
from typing import Optional, Set

logger = logging.getLogger(__name__)


class ClaudeProcessManager:
    """
    Singleton manager that tracks all running Claude subprocesses.

    Ensures all Claude processes are terminated on program exit,
    whether it's a clean exit, Ctrl+C, or crash.
    """

    _instance: Optional['ClaudeProcessManager'] = None
    _lock = threading.Lock()

    def __new__(cls):
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
                    cls._instance._initialized = False
        return cls._instance

    def __init__(self):
        if self._initialized:
            return
        self._initialized = True
        self._processes: Set[subprocess.Popen] = set()
        self._processes_lock = threading.Lock()

        # Register atexit handler to kill processes on exit
        atexit.register(self.kill_all)

    def register(self, process: subprocess.Popen) -> None:
        """Register a subprocess for tracking."""
        with self._processes_lock:
            self._processes.add(process)
            logger.debug(f"Registered Claude process {process.pid}")

    def unregister(self, process: subprocess.Popen) -> None:
        """Unregister a subprocess (after it completes normally)."""
        with self._processes_lock:
            self._processes.discard(process)
            logger.debug(f"Unregistered Claude process {process.pid}")

    def kill_all(self, timeout: float = 5.0) -> int:
        """
        Kill all tracked Claude processes.

        Args:
            timeout: Seconds to wait for graceful termination before force kill

        Returns:
            Number of processes killed
        """
        killed = 0

        with self._processes_lock:
            processes_to_kill = list(self._processes)
            self._processes.clear()

        for proc in processes_to_kill:
            try:
                if proc.poll() is None:  # Still running
                    logger.info(f"Terminating Claude process {proc.pid}")
                    # On Windows, use taskkill with /T to kill the entire process tree
                    # This is necessary because shell=True creates a cmd.exe that spawns node.exe
                    if sys.platform == 'win32':
                        try:
                            subprocess.run(
                                f'taskkill /F /T /PID {proc.pid}',
                                shell=True,
                                capture_output=True,
                                timeout=5
                            )
                        except Exception:
                            proc.kill()
                    else:
                        proc.terminate()
                    killed += 1
            except Exception as e:
                logger.debug(f"Error terminating process: {e}")

        # Wait briefly for processes to fully terminate
        for proc in processes_to_kill:
            try:
                proc.wait(timeout=timeout / len(processes_to_kill) if processes_to_kill else timeout)
            except subprocess.TimeoutExpired:
                # Force kill if still running
                try:
                    logger.warning(f"Force killing Claude process {proc.pid}")
                    if sys.platform == 'win32':
                        subprocess.run(
                            f'taskkill /F /T /PID {proc.pid}',
                            shell=True,
                            capture_output=True,
                            timeout=5
                        )
                    else:
                        proc.kill()
                except Exception:
                    pass
            except Exception:
                pass

        return killed

    @property
    def running_count(self) -> int:
        """Get the number of currently running Claude processes."""
        with self._processes_lock:
            return sum(1 for p in self._processes if p.poll() is None)


# Global instance
_manager: Optional[ClaudeProcessManager] = None


def get_process_manager() -> ClaudeProcessManager:
    """Get the global process manager instance."""
    global _manager
    if _manager is None:
        _manager = ClaudeProcessManager()
    return _manager


def run_claude_with_tracking(
    cmd: str,
    cwd: str,
    timeout: int = 600,
    input_text: Optional[str] = None,
) -> subprocess.CompletedProcess:
    """
    Run a Claude command with process tracking.

    This wraps subprocess.run() but tracks the process so it can be
    killed on program exit.

    Args:
        cmd: Command to run
        cwd: Working directory
        timeout: Timeout in seconds
        input_text: Optional input to pass to stdin

    Returns:
        CompletedProcess result
    """
    manager = get_process_manager()

    # Use Popen for tracking
    # Use UTF-8 encoding explicitly to handle Claude's output on Windows
    proc = subprocess.Popen(
        cmd,
        shell=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        stdin=subprocess.PIPE if input_text else None,
        text=True,
        encoding='utf-8',
        errors='replace',
        cwd=cwd,
    )

    manager.register(proc)

    try:
        stdout, stderr = proc.communicate(input=input_text, timeout=timeout)
        return subprocess.CompletedProcess(
            args=cmd,
            returncode=proc.returncode,
            stdout=stdout,
            stderr=stderr,
        )
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
        raise
    finally:
        manager.unregister(proc)
