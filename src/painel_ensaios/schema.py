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
def _alias_index() -> dict[str, tuple[str, int]]:
    """nome de coluna normalizado -> (sinal, prioridade). Prioridade = posição na lista de aliases."""
    idx: dict[str, tuple[str, int]] = {}
    for canon, spec in config.load("signals")["signals"].items():
        aliases = list(spec.get("aliases") or [])
        for i, a in enumerate(aliases):
            idx.setdefault(_norm(a), (canon, i))
        idx.setdefault(_norm(canon), (canon, len(aliases)))
    return idx


def all_signals() -> dict[str, dict]:
    return dict(config.load("signals")["signals"])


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
    return SignalInfo(name, name, "", "sem sinal")


def canonical(col: str) -> tuple[str, int] | None:
    """(sinal, prioridade) de uma coluna original, ou None se nenhum alias casa."""
    c = _alias_index().get(_norm(col))
    if c:
        return c
    for p in config.load("signals").get("patterns", []):
        m = re.match(p["regex"], str(col).strip())
        if m:
            return p["template"].format(n=int(m.group(1))), 0
    return None


def canonical_name(col: str) -> str | None:
    c = canonical(col)
    return c[0] if c else None


def safe_name(col: str) -> str:
    """Nome de coluna sem sinal definido, usável nas expressões (letras, números e _)."""
    s = re.sub(r"\W+", "_", str(col).strip(), flags=re.UNICODE).strip("_") or "coluna"
    return s if not s[0].isdigit() else f"c_{s}"


@dataclass
class CanonResult:
    df: pd.DataFrame                 # t_s + sinais + colunas sem sinal (nome original)
    mapping: dict[str, str]          # sinal -> coluna original
    ranks: dict[str, int]            # sinal -> prioridade do alias usado (0 = preferido)
    unmapped: list[str]              # colunas numéricas sem sinal (já com nome seguro)
    sentinels: dict[str, int]        # sinal -> nº de valores sentinela removidos
    columns: list[dict]              # uma linha por coluna original: como foi tratada


def canonicalize(raw: pd.DataFrame) -> CanonResult:
    """Converte as colunas de UMA fonte de dados para os sinais de signals.yaml.

    Se duas colunas casam com o mesmo sinal, fica a de alias mais à esquerda na
    lista. Colunas numéricas sem alias ficam com o nome original."""
    sentinel = float(config.load("signals").get("sentinel_abs", 1e30))
    out = {"t_s": raw["t_s"].astype(float).to_numpy()}
    mapping, ranks, unmapped, sentinels, report = {}, {}, [], {}, []
    plan = []
    for col in raw.columns:
        if col == "t_s":
            continue
        c = canonical(col)
        if c is None and _norm(col) in _time_cols():
            report.append(dict(coluna=str(col), sinal="t_s", origem="tempo"))
            continue
        if c is None:
            if not pd.api.types.is_numeric_dtype(raw[col]):
                report.append(dict(coluna=str(col), sinal=None, origem="texto (ignorada)"))
                continue
            plan.append((10 ** 6, col, None))
        else:
            plan.append((c[1], col, c[0]))
    plan.sort(key=lambda p: p[0])
    for rank, col, canon in plan:
        name = canon or safe_name(col)
        if name in out:
            report.append(dict(coluna=str(col), sinal=name, origem="repetida (alias de menor prioridade)"))
            continue
        v = pd.to_numeric(raw[col], errors="coerce").astype(float).to_numpy()
        bad = np.abs(v) > sentinel
        if bad.any():
            sentinels[name] = int(bad.sum())
            v = np.where(bad, np.nan, v)
        out[name] = v
        if canon:
            mapping[canon], ranks[canon] = col, rank
            report.append(dict(coluna=str(col), sinal=canon, origem=f"alias {rank + 1}"))
        else:
            unmapped.append(name)
            report.append(dict(coluna=str(col), sinal=name, origem="sem sinal (nome original)"))
    df = pd.DataFrame(out)
    df = df[np.isfinite(df["t_s"])].sort_values("t_s", kind="stable").reset_index(drop=True)
    return CanonResult(df, mapping, ranks, unmapped, sentinels, report)


@lru_cache(maxsize=None)
def _time_cols() -> set[str]:
    tc = config.load("signals").get("time_columns") or {}
    names = [c for v in tc.values() for c in v] if isinstance(tc, dict) else list(tc)
    return {_norm(c) for c in names} | {
        "ticktimems", "ticktime", "time", "scan", "iterations", "tiempo", "fecha", "timestamp"}


config.on_reload(_alias_index.cache_clear)
config.on_reload(_time_cols.cache_clear)


def temperature_columns(df: pd.DataFrame) -> list[str]:
    return [c for c in df.columns if c.startswith("T_")]


def cell_columns(df: pd.DataFrame) -> list[str]:
    return sorted(c for c in df.columns if c.startswith("T_cell_"))
