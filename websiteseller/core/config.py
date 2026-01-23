"""Configuration management for WebsiteSeller."""

import os
from pathlib import Path
from typing import Any, Optional
import yaml

from .exceptions import ConfigError


class Config:
    """Application configuration manager."""

    DEFAULT_CONFIG = {
        'db_path': 'data/websiteseller.db',
        'photos_dir': 'data/photos',
        'demos_dir': 'output',
        'templates_dir': 'templates',
        'leads_dir': 'leads',
        'demo_buffer_size': 10,
        'demo_base_url': 'http://localhost:8000',
        'demo_expiry_days': 30,
        'template_buffer_size': 5,
        'default_sort': 'priority_score',
        'follow_up_default_days': 3,
        'auto_reject_ignore_count': 3,
        'current_business_type': 'plumber',
    }

    def __init__(self, config_path: Optional[str] = None):
        self.base_dir = Path(__file__).parent.parent.parent
        self.config_path = Path(config_path) if config_path else self.base_dir / 'config.yaml'
        self._config = dict(self.DEFAULT_CONFIG)
        self._load()

    def _load(self) -> None:
        """Load configuration from YAML file."""
        if self.config_path.exists():
            try:
                with open(self.config_path, 'r') as f:
                    loaded = yaml.safe_load(f) or {}
                    self._config.update(loaded)
            except yaml.YAMLError as e:
                raise ConfigError(f"Failed to parse config file: {e}")

    def save(self) -> None:
        """Save current configuration to YAML file."""
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.config_path, 'w') as f:
            yaml.dump(self._config, f, default_flow_style=False)

    def get(self, key: str, default: Any = None) -> Any:
        """Get a configuration value."""
        return self._config.get(key, default)

    def set(self, key: str, value: Any) -> None:
        """Set a configuration value."""
        self._config[key] = value

    @property
    def db_path(self) -> Path:
        """Get absolute database path."""
        return self.base_dir / self._config['db_path']

    @property
    def photos_dir(self) -> Path:
        """Get absolute photos directory path."""
        return self.base_dir / self._config['photos_dir']

    @property
    def demos_dir(self) -> Path:
        """Get absolute demos directory path."""
        return self.base_dir / self._config['demos_dir']

    @property
    def templates_dir(self) -> Path:
        """Get absolute templates directory path."""
        return self.base_dir / self._config['templates_dir']

    @property
    def leads_dir(self) -> Path:
        """Get absolute leads directory path."""
        return self.base_dir / self._config['leads_dir']

    @property
    def demo_buffer_size(self) -> int:
        return int(self._config['demo_buffer_size'])

    @property
    def template_buffer_size(self) -> int:
        return int(self._config['template_buffer_size'])

    @property
    def demo_base_url(self) -> str:
        return self._config['demo_base_url']

    @property
    def demo_expiry_days(self) -> int:
        return int(self._config['demo_expiry_days'])

    @property
    def follow_up_default_days(self) -> int:
        return int(self._config['follow_up_default_days'])

    @property
    def auto_reject_ignore_count(self) -> int:
        return int(self._config['auto_reject_ignore_count'])

    @property
    def current_business_type(self) -> str:
        return self._config['current_business_type']

    @current_business_type.setter
    def current_business_type(self, value: str) -> None:
        self._config['current_business_type'] = value
        self.save()

    @property
    def demo_url_override(self) -> Optional[str]:
        """Get the demo URL override (custom domain)."""
        return self._config.get('demo_url_override')

    @demo_url_override.setter
    def demo_url_override(self, value: Optional[str]) -> None:
        """Set or clear the demo URL override."""
        if value:
            self._config['demo_url_override'] = value
        elif 'demo_url_override' in self._config:
            del self._config['demo_url_override']
        self.save()

    def transform_demo_url(self, url: Optional[str]) -> Optional[str]:
        """Transform a demo URL using the override if set."""
        if not url:
            return url
        override = self.demo_url_override
        if not override:
            return url
        # Replace localhost base with override
        # e.g., http://localhost:8000/plumber/slug -> https://example.com/plumber/slug
        base = self.demo_base_url  # http://localhost:8000
        if url.startswith(base):
            return override.rstrip('/') + url[len(base):]
        return url

    @property
    def cloudflare_project(self) -> Optional[str]:
        """Get the Cloudflare Pages project name."""
        return self._config.get('cloudflare', {}).get('project_name')

    @cloudflare_project.setter
    def cloudflare_project(self, value: str) -> None:
        """Set the Cloudflare Pages project name."""
        if 'cloudflare' not in self._config:
            self._config['cloudflare'] = {}
        self._config['cloudflare']['project_name'] = value
        self.save()

    @property
    def cloudflare_auto_deploy(self) -> bool:
        """Get whether auto-deploy is enabled."""
        return self._config.get('cloudflare', {}).get('auto_deploy', False)

    @cloudflare_auto_deploy.setter
    def cloudflare_auto_deploy(self, value: bool) -> None:
        """Set auto-deploy enabled/disabled."""
        if 'cloudflare' not in self._config:
            self._config['cloudflare'] = {}
        self._config['cloudflare']['auto_deploy'] = value
        self.save()

    def ensure_directories(self) -> None:
        """Create necessary directories if they don't exist."""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.photos_dir.mkdir(parents=True, exist_ok=True)
        self.demos_dir.mkdir(parents=True, exist_ok=True)
        self.templates_dir.mkdir(parents=True, exist_ok=True)
        self.leads_dir.mkdir(parents=True, exist_ok=True)
