#!/usr/bin/env python3
"""
Magnum - Lead Management & Demo Generation System

A terminal-based sales automation tool for selling websites to local businesses.
"""

import sys
import signal
import logging
import os
from pathlib import Path

# Add project root to path
project_root = Path(__file__).parent
sys.path.insert(0, str(project_root))

from magnum.agents.process_manager import get_process_manager

# Configure logging
logging.basicConfig(
    level=logging.WARNING,
    format='%(asctime)s [%(levelname)s] %(message)s',
    datefmt='%H:%M:%S'
)

from magnum.core.app import create_app

# Global app reference for signal handler
_app = None

# Save Windows console mode at startup so we can restore it on exit.
# Rich enables Virtual Terminal Processing which changes how the console
# handles escape sequences. If the program exits without restoring the
# original mode, arrow keys break (show ^[[A) and other input corruption.
_saved_console_modes = None

def _save_console_modes():
    """Save Windows console input + output modes."""
    global _saved_console_modes
    if os.name != 'nt':
        return
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        modes = {}
        for name, handle_id in (('stdin', -10), ('stdout', -11)):
            handle = kernel32.GetStdHandle(handle_id)
            mode = ctypes.c_ulong()
            if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                modes[handle_id] = mode.value
        _saved_console_modes = modes
    except Exception:
        pass

def _restore_console_modes():
    """Restore Windows console modes saved at startup."""
    if not _saved_console_modes:
        return
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        for handle_id, mode in _saved_console_modes.items():
            handle = kernel32.GetStdHandle(handle_id)
            kernel32.SetConsoleMode(handle, mode)
    except Exception:
        pass


def signal_handler(signum, frame):
    """Handle interrupt signals for clean shutdown."""
    print("\n\nShutting down...")
    # Kill Claude processes first (most important to save tokens)
    try:
        manager = get_process_manager()
        killed = manager.kill_all(timeout=3.0)
        if killed > 0:
            print(f"Terminated {killed} Claude process(es)")
    except:
        pass
    if _app:
        try:
            _app._cleanup()
        except:
            pass
    _restore_console_modes()
    os._exit(0)


def main():
    """Main entry point."""
    global _app

    _save_console_modes()

    # Set up signal handlers
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    try:
        _app = create_app()
        _app.run()
    except KeyboardInterrupt:
        print("\n\nInterrupted. Goodbye!")
        if _app:
            try:
                _app._cleanup()
            except:
                pass
        _restore_console_modes()
        sys.exit(0)
    except Exception as e:
        print(f"\nError: {e}")
        _restore_console_modes()
        sys.exit(1)
    finally:
        _restore_console_modes()


if __name__ == "__main__":
    main()
