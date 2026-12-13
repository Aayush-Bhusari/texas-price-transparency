"""Every project path in one place.

Paths resolve against the project root: the current directory by default, or PRICETX_ROOT when set.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _default_root() -> Path:
    return Path(os.environ.get("PRICETX_ROOT", ".")).resolve()


@dataclass(frozen=True)
class Paths:
    root: Path = field(default_factory=_default_root)

    @property
    def config(self) -> Path:
        return self.root / "config"

    @property
    def codes(self) -> Path:
        return self.config / "shoppable_codes.csv"

    @property
    def networks(self) -> Path:
        return self.config / "networks.csv"

    @property
    def data(self) -> Path:
        return self.root / "data"

    @property
    def raw(self) -> Path:
        return self.data / "raw"

    @property
    def extracted(self) -> Path:
        return self.data / "extracted"

    @property
    def reference(self) -> Path:
        return self.data / "reference"

    @property
    def profile(self) -> Path:
        return self.data / "profile"

    @property
    def warehouse(self) -> Path:
        return self.data / "warehouse.duckdb"

    @property
    def site_data(self) -> Path:
        return self.root / "site" / "data"
