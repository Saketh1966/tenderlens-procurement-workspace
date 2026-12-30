"""Typed configuration loader for TenderLens."""

from __future__ import annotations

import os
from pathlib import Path

import yaml
from pydantic import BaseModel


class DatasetConfig(BaseModel):
    name: str
    docs_url: str
    api_url: str
    license: str
    license_url: str


class RetrievalConfig(BaseModel):
    embedding_model: str
    local_model_dir: str
    rrf_k: int = 60
    bm25_weight: float = 0.45
    dense_weight: float = 0.55
    top_k: int = 10


class TenderLensConfig(BaseModel):
    seed: int = 42
    dataset: DatasetConfig
    retrieval: RetrievalConfig


def get_project_root() -> Path:
    return Path(__file__).resolve().parents[2]


def load_config(config_path: str | Path | None = None) -> TenderLensConfig:
    root = get_project_root()
    path = Path(config_path or os.getenv("TENDERLENS_CONFIG_PATH") or (root / "config" / "default.yaml"))
    if not path.is_absolute():
        path = root / path
    with path.open("r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh)
    return TenderLensConfig.model_validate(raw)
