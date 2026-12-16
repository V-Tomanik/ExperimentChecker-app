"""Converte colunas originais para o esquema único de sinais."""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

import numpy as np
import pandas as pd

from . import config


@dataclass(frozen=True)
class SignalInfo:
    name: str
    label: str
    unit: str
    group: str
    confirmar: bool = False


def _norm(name: str) -> str:
    return re.sub(r"[\s_()\[\]]+", "", str(name)).lower()


@lru_cache(maxsize=None)
def _alias_index() -> dict[str, str]:
    idx = {}
    for canon, spec in config.load("signals")["signals"].items():
        idx[_norm(canon)] = canon
        for a in spec.get("aliases", []):
            idx[_norm(a)] = canon
    return idx


def signal_info(name: str) -> SignalInfo:
    sc = config.load("signals")
    spec = sc["signals"].get(name)
    if spec:
        return SignalInfo(name, spec.get("label", name), spec.get("unit", ""), spec.get("group", "outros"),
                          bool(spec.get("confirmar", False)))
    for p in sc.get("patterns", []):
        m = re.fullmatch(p["template"].split("{")[0] + r"(\d+)", name)
        if m:
            n = int(m.group(1))
            return SignalInfo(name, p["label"].format(n=n), p["unit"], p["group"])
    return SignalInfo(name, name, "", "outros")


def canonical_name(col: str) -> str | None:
    c = _alias_index().get(_norm(col))
    if c:
        return c
    for p in config.load("signals").get("patterns", []):
        m = re.match(p["regex"], str(col).strip())
        if m:
            return p["template"].format(n=int(m.group(1)))
    return None


@dataclass
class CanonResult:
    df: pd.DataFrame
    mapping: dict[str, str]          # canônico -> coluna original
    unmapped: list[str]
    sentinels: dict[str, int]        # canônico -> nº de valores sentinela removidos


def canonicalize(raw: pd.DataFrame) -> CanonResult:
    sentinel = float(config.load("signals").get("sentinel_abs", 1e30))
    out = {"t_s": raw["t_s"].astype(float).to_numpy()}
    mapping, unmapped, sentinels = {}, [], {}
    for col in raw.columns:
        if col == "t_s":
            continue
        canon = canonical_name(col)
        if canon is None:
            if pd.api.types.is_numeric_dtype(raw[col]):
                unmapped.append(col)
            continue
        if canon in out:          # duplicado: mantém o primeiro
            continue
        v = pd.to_numeric(raw[col], errors="coerce").astype(float).to_numpy()
        bad = np.abs(v) > sentinel
        if bad.any():
            sentinels[canon] = int(bad.sum())
            v = np.where(bad, np.nan, v)
        out[canon] = v
        mapping[canon] = col
    df = pd.DataFrame(out)
    df = df[np.isfinite(df["t_s"])].sort_values("t_s", kind="stable").reset_index(drop=True)
    return CanonResult(df, mapping, unmapped, sentinels)


def temperature_columns(df: pd.DataFrame) -> list[str]:
    return [c for c in df.columns if c.startswith("T_")]


def cell_columns(df: pd.DataFrame) -> list[str]:
    return sorted(c for c in df.columns if c.startswith("T_cell_"))
