"""Everything a phase needs, opened once per run and closed on the way out."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from magnum import config as config_module
from magnum.config import Config
from magnum.store import Store

if TYPE_CHECKING:
    from magnum.llm.base import LLM
    from magnum.sites.hosting import Hosting


@dataclass
class Session:
    config: Config
    store: Store
    llm: "LLM | None"
    hosting: "Hosting"

    @classmethod
    def open(cls, config: Config | None = None) -> "Session":
        from magnum.llm import get_llm
        from magnum.phases.generate import seed_templates
        from magnum.sites.hosting import Hosting

        config = config or config_module.load()
        store = Store()
        seed_templates(store, config.business_type)
        return cls(config, store, get_llm(config), Hosting(store, config))

    def reload(self, config: Config) -> None:
        """Pick up new settings without losing the open database."""
        from magnum.llm import get_llm
        from magnum.sites.hosting import Hosting

        self.hosting.stop()
        self.config = config
        self.llm = get_llm(config)
        self.hosting = Hosting(self.store, config)

    def close(self) -> None:
        self.hosting.stop()
        self.store.close()
