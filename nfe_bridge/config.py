"""Settings from a TOML file, with environment variables for anything secret."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .documents import is_valid_cnpj, only_digits


@dataclass(frozen=True)
class Settings:
    database: str = "data/bridge.db"
    inbox: str = "data/inbox"
    erp_seed: str = "examples/erp_seed.json"
    our_cnpjs: tuple[str, ...] = ()
    cfop_natures: dict[str, str] = field(default_factory=dict)
    secret_key: str = ""

    @classmethod
    def load(cls, path: str | Path | None = None) -> Settings:
        path = Path(path or os.environ.get("BRIDGE_CONFIG", "config/settings.toml"))
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        cnpjs = tuple(only_digits(c) for c in data.get("companies", {}).get("cnpjs", []))
        bad = [c for c in cnpjs if not is_valid_cnpj(c)]
        if bad:
            raise ValueError(f"invalid CNPJ in [companies]: {', '.join(bad)}")
        return cls(
            database=os.environ.get("BRIDGE_DATABASE", data.get("database", cls.database)),
            inbox=os.environ.get("BRIDGE_INBOX", data.get("inbox", cls.inbox)),
            erp_seed=data.get("erp_seed", cls.erp_seed),
            our_cnpjs=cnpjs,
            cfop_natures={str(k): str(v) for k, v in data.get("cfop_natures", {}).items()},
            secret_key=os.environ.get("BRIDGE_SECRET_KEY", ""),
        )
