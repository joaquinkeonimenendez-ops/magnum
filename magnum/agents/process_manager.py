"""Process manager for tracking and terminating Claude subprocesses."""

import atexit
import logging
import subprocess
import threading
import sys
from pathlib import Path
from typing import Optional, Set

logger = logging.getLogger(__name__)

# Dedicated file logger for Claude process tracking
_claude_logger: Optional[logging.Logger] = None


def get_claude_logger() -> logging.Logger:
    """Get the dedicated Claude process logger that writes to a file."""
    global _claude_logger
    if _claude_logger is None:
        _claude_logger = logging.getLogger('claude_processes')
        _claude_logger.setLevel(logging.DEBUG)
        _claude_logger.propagate = False  # Don't send to root logger (terminal)

        # Create logs directory
        log_dir = Path(__file__).parent.parent.parent / 'logs'
        log_dir.mkdir(exist_ok=True)
        log_file = log_dir / 'claude_processes.log'

        handler = logging.FileHandler(log_file, encoding='utf-8')
        handler.setFormatter(logging.Formatter(
            '%(asctime)s | %(message)s',
            datefmt='%Y-%m-%d %H:%M:%S'
        ))
        _claude_logger.addHandler(handler)
    return _claude_logger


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
        self._process_contexts: dict[int, str] = {}  # PID -> context string
        self._processes_lock = threading.Lock()

        # Register atexit handler to kill processes on exit
        atexit.register(self.kill_all)

    def register(self, process: subprocess.Popen, context: Optional[str] = None) -> None:
        """Register a subprocess for tracking."""
        with self._processes_lock:
            self._processes.add(process)
            if context:
                self._process_contexts[process.pid] = context
            count = len(self._processes)
        os_count = self._get_os_claude_count()
        ctx = f" [{context}]" if context else ""
        get_claude_logger().info(f"SPAWN{ctx} | PID {process.pid} | Tracked: {count} | OS claude.exe: {os_count}")

    def unregister(self, process: subprocess.Popen) -> None:
        """Unregister a subprocess (after it completes normally)."""
        with self._processes_lock:
            self._processes.discard(process)
            context = self._process_contexts.pop(process.pid, None)
            count = len(self._processes)
        os_count = self._get_os_claude_count()
        ctx = f" [{context}]" if context else ""
        get_claude_logger().info(f"EXIT {ctx} | PID {process.pid} | Tracked: {count} | OS claude.exe: {os_count}")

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

    def _get_os_claude_count(self) -> int:
        """Get the actual number of claude.exe processes from the OS."""
        if sys.platform != 'win32':
            return -1  # Not implemented for non-Windows
        try:
            result = subprocess.run(
                'tasklist /FI "IMAGENAME eq claude.exe" /FO CSV /NH',
                shell=True,
                capture_output=True,
                text=True,
                timeout=5
            )
            if result.returncode == 0 and 'claude.exe' in result.stdout.lower():
                # Count lines that contain claude.exe
                return sum(1 for line in result.stdout.strip().split('\n') if 'claude.exe' in line.lower())
            return 0
        except Exception:
            return -1  # Error getting count

    def get_status_report(self) -> str:
        """Get a detailed status report of Claude processes."""
        tracked = self.running_count
        os_count = self._get_os_claude_count()
        with self._processes_lock:
            pids = [p.pid for p in self._processes if p.poll() is None]
        return f"Tracked: {tracked} (PIDs: {pids}) | OS claude.exe: {os_count}"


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
    context: Optional[str] = None,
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
        context: Optional context string for logging (e.g., variant name)

    Returns:
        CompletedProcess result
    """
    manager = get_process_manager()
    log = get_claude_logger()
    ctx = f" [{context}]" if context else ""

    log.info(f"START{ctx} | cwd: {cwd}")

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

    manager.register(proc, context)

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
