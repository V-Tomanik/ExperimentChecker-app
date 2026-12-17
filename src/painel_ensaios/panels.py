"""Define os gráficos do painel (usado pelo app e pelo relatório HTML)."""
from __future__ import annotations

import fnmatch
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from . import schema
from .checks import Report


@dataclass
class Trace:
    name: str
    y: np.ndarray
    unit: str
    dash: bool = False
    axis: str = "y"            # "y" (esquerda) ou "y2" (direita)


@dataclass
class Panel:
    key: str
    title: str
    ylabel: str
    traces: list[Trace] = field(default_factory=list)
    y2label: str = ""
    band: tuple | None = None   # (nome, y_min, y_max) para faixa sombreada (células)
    ausentes: list = field(default_factory=list)   # nomes do graficos.yaml que não existem (nem sinal nem coluna)


def _robust(df, cols, limit_K):
    """Separa as colunas que acompanham a mediana das que fogem mais de limit_K."""
    sub = df[cols]
    dev = sub.sub(sub.median(axis=1), axis=0).median()
    good = [c for c in cols if abs(dev[c]) <= limit_K]
    return (good or cols), [c for c in cols if c not in good]


def _tr(e, sig, **kw) -> Trace:
    info = schema.signal_info(sig)
    name = info.label + (" (?)" if info.confirmar else "")
    return Trace(name, e.df[sig].to_numpy(dtype=float), info.unit, **kw)


def _original_to_signal(e) -> dict[str, str]:
    """Nome original da coluna (como no arquivo/dataset unificado) -> sinal."""
    out = {}
    for c in e.columns:
        if c.get("sinal") and c.get("coluna"):
            out.setdefault(str(c["coluna"]), c["sinal"])
    return out


def _expand(e, pats, missing: list | None = None) -> list[str]:
    """Sinais de um painel. Aceita o nome do sinal (T_cell_01), o nome original da coluna
    (BT1, V_MOD) e padrões com * nos dois."""
    out = []
    cols = [c for c in e.df.columns if c != "t_s"]
    orig = _original_to_signal(e)
    for p in pats or []:
        p = str(p)
        if any(ch in p for ch in "*?["):
            hits = sorted(c for c in cols if fnmatch.fnmatchcase(c, p))
            hits += sorted(orig[o] for o in orig if fnmatch.fnmatchcase(o, p) and orig[o] in cols)
            hits = [h for h in dict.fromkeys(hits) if h not in out]
            if not hits and missing is not None:
                missing.append(p)
            out += hits
        else:
            sig = p if p in cols else orig.get(p) or (schema.canonical_name(p) if schema.canonical_name(p) in cols
                                                       else None)
            if sig is None or not e.has(sig):
                # só avisa de nome desconhecido (erro de digitação); sinal conhecido que este
                # ensaio não tem é normal (os painéis servem a vários rigs)
                if missing is not None and p not in schema.all_signals() and schema.canonical_name(p) is None:
                    missing.append(p)
            elif sig not in out:
                out.append(sig)
    return [s for s in out if e.has(s)]


def _dashed(sig, pats) -> bool:
    return any(fnmatch.fnmatchcase(sig, p) for p in pats or [])


def build(rep: Report) -> list[Panel]:
    from . import config
    gcfg = config.load("graficos")
    e = rep.ensaio
    panels: list[Panel] = []
    for spec in gcfg.get("paineis") or []:
        title = spec.get("titulo", spec.get("chave", ""))
        p = Panel(spec.get("chave", title), title, spec.get("unidade", ""), y2label=spec.get("unidade_y2", ""))
        dash = spec.get("tracejado") or []
        faixa = spec.get("faixa")
        if faixa is None and spec.get("faixa_celulas") is True:      # formato antigo
            faixa = ["T_cell_*"]
        if faixa:
            cols = _expand(e, faixa if isinstance(faixa, list) else [faixa], p.ausentes)
            if len(cols) >= 2:
                tirados = []
                if spec.get("faixa_ignorar_desvio_K") is not None:
                    cols, tirados = _robust(e.df, cols, float(spec["faixa_ignorar_desvio_K"]))
                sub = e.df[cols]
                if spec.get("faixa_valida"):
                    lo, hi = spec["faixa_valida"]
                    sub = sub.where((sub > lo) & (sub < hi))
                nome = f"Min–max band ({len(cols)} signals)"
                if tirados:
                    nome += ", without " + ", ".join(schema.signal_info(c).label for c in tirados)
                p.band = (nome, sub.min(axis=1).to_numpy(), sub.max(axis=1).to_numpy())
        for s in _expand(e, spec.get("sinais"), p.ausentes):
            p.traces.append(_tr(e, s, dash=_dashed(s, dash)))
        for s in _expand(e, spec.get("sinais_y2"), p.ausentes):
            p.traces.append(_tr(e, s, axis="y2", dash=_dashed(s, dash)))
        if p.traces or p.band:
            panels.append(p)
    return panels


def decimate(t: np.ndarray, y: np.ndarray, max_points: int = 4000):
    """Reduz pontos preservando picos (mín e máx por bloco)."""
    n = len(t)
    if n <= max_points:
        return t, y
    k = int(np.ceil(n / (max_points / 2)))
    m = (n // k) * k
    tb, yb = t[:m].reshape(-1, k), y[:m].reshape(-1, k)
    with np.errstate(all="ignore"):
        safe = np.where(np.isfinite(yb), yb, np.nan)
        all_nan = np.all(np.isnan(safe), axis=1)
        safe_fill = np.where(np.isnan(safe), 0, safe)
        imin = np.where(all_nan, 0, np.nanargmin(np.where(np.isnan(safe), np.inf, safe_fill), axis=1))
        imax = np.where(all_nan, 0, np.nanargmax(np.where(np.isnan(safe), -np.inf, safe_fill), axis=1))
    rows = np.arange(len(tb))
    lo, hi = np.minimum(imin, imax), np.maximum(imin, imax)
    tt = np.column_stack([tb[rows, lo], tb[rows, hi]]).ravel()
    yy = np.column_stack([yb[rows, lo], yb[rows, hi]]).ravel()
    return tt, yy


def time_axis(rep: Report) -> np.ndarray:
    return rep.ensaio.df["t_s"].to_numpy() / 60.0
