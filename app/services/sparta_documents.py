"""Canonical, versioned training agreements for Sparta."""

import hashlib
import json
from pathlib import Path


DEFAULT_AGREEMENTS = json.loads(Path(__file__).with_name("sparta_agreements.json").read_text(encoding="utf-8"))


def training_agreements(saved: dict | None, *, use_sparta_defaults: bool = True) -> dict:
    agreements = {}
    contents = {**(DEFAULT_AGREEMENTS if use_sparta_defaults else {}), **(saved or {})}
    for audience, content in contents.items():
        version = hashlib.sha256(json.dumps(content, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        agreements[audience] = {**content, "version": version}
    return agreements
