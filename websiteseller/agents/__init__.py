"""AI agents package for WebsiteSeller."""

from .claude_runner import (
    run_claude_agent,
    validate_template,
    generate_master_template,
    generate_variant,
    get_style_for_index,
    VARIANT_STYLES,
    VariantStyle,
)
from .process_manager import (
    get_process_manager,
    run_claude_with_tracking,
    ClaudeProcessManager,
)

__all__ = [
    'run_claude_agent',
    'validate_template',
    'generate_master_template',
    'generate_variant',
    'get_style_for_index',
    'VARIANT_STYLES',
    'VariantStyle',
    'get_process_manager',
    'run_claude_with_tracking',
    'ClaudeProcessManager',
]
