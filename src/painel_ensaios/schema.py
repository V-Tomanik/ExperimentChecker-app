"""Converte colunas originais para o esquema único de sinais."""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

import numpy as np
import pandas as pd

from . import config, mapping as usermap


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


def all_signals() -> dict[str, dict]:
    """Sinais canônicos do signals.yaml mais os sinais novos criados no mapeamento."""
    out = dict(config.load("signals")["signals"])
    for k, v in usermap.load().sinais.items():
        out.setdefault(k, v or {})
    return out


def signal_info(name: str) -> SignalInfo:
    sc = config.load("signals")
    spec = sc["signals"].get(name) or usermap.load().sinais.get(name)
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
    columns: list[dict] = None       # uma linha por coluna original: como foi tratada


def canonicalize(raw: pd.DataFrame, test_name: str | None = None) -> CanonResult:
    """Converte as colunas para os sinais canônicos.

    O mapeamento do usuário (mapeamento.yaml) vem antes dos aliases e pode
    ignorar colunas ou corrigir escala/offset.
    """
    sentinel = float(config.load("signals").get("sentinel_abs", 1e30))
    out = {"t_s": raw["t_s"].astype(float).to_numpy()}
    mapping, unmapped, sentinels, report = {}, [], {}, []
    urules = usermap.rules_for(test_name)
    plan = []
    for col in raw.columns:
        if col == "t_s":
            continue
        ur = usermap.find(urules, col)
        if ur is not None:
            if ur.ignorar:
                report.append(dict(coluna=str(col), sinal=None, origem="ignorada (usuário)", escopo=ur.escopo,
                                   escala=1.0, offset=0.0))
                continue
            plan.append((0, col, ur.sinal, ur))
        else:
            canon = canonical_name(col)
            if canon is None and _norm(col) in _time_cols():
                report.append(dict(coluna=str(col), sinal="t_s", origem="tempo", escopo="", escala=1.0, offset=0.0))
                continue
            if canon is None:
                numeric = pd.api.types.is_numeric_dtype(raw[col])
                if numeric:
                    unmapped.append(col)
                report.append(dict(coluna=str(col), sinal=None, origem="não reconhecida" if numeric else "texto",
                                   escopo="", escala=1.0, offset=0.0))
                continue
            plan.append((1, col, canon, None))
    plan.sort(key=lambda p: p[0])            # mapeamento do usuário primeiro
    for _, col, canon, ur in plan:
        if canon in out:          # duplicado: mantém o primeiro
            report.append(dict(coluna=str(col), sinal=canon, origem="duplicada (descartada)",
                               escopo="", escala=1.0, offset=0.0))
            continue
        v = pd.to_numeric(raw[col], errors="coerce").astype(float).to_numpy()
        bad = np.abs(v) > sentinel
        if bad.any():
            sentinels[canon] = int(bad.sum())
            v = np.where(bad, np.nan, v)
        if ur is not None and (ur.escala != 1.0 or ur.offset != 0.0):
            v = v * ur.escala + ur.offset
        out[canon] = v
        mapping[canon] = col
        report.append(dict(coluna=str(col), sinal=canon, origem="usuário" if ur is not None else "automático",
                           escopo=ur.escopo if ur else "", escala=ur.escala if ur else 1.0,
                           offset=ur.offset if ur else 0.0))
    df = pd.DataFrame(out)
    df = df[np.isfinite(df["t_s"])].sort_values("t_s", kind="stable").reset_index(drop=True)
    return CanonResult(df, mapping, unmapped, sentinels, report)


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
