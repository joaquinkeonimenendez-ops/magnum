#!/usr/bin/env python3
"""
WebsiteSeller - Lead Management & Demo Generation System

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

from websiteseller.agents.process_manager import get_process_manager

# Configure logging
logging.basicConfig(
    level=logging.WARNING,
    format='%(asctime)s [%(levelname)s] %(message)s',
    datefmt='%H:%M:%S'
)

from websiteseller.core.app import create_app

# Global app reference for signal handler
_app = None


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
    os._exit(0)


def main():
    """Main entry point."""
    global _app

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
        sys.exit(0)
    except Exception as e:
        print(f"\nError: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
