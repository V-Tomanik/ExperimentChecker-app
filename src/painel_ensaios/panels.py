"""Define os gráficos do painel (usado pelo app e pelo relatório HTML)."""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from . import heat, schema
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


LOOP = ["T_heater_out", "T_valve_in", "T_return", "T_cp_in", "T_cp_out", "T_hx_in", "T_hx_out",
        "T_tank_in", "T_tank_out", "T_ctrl_ref", "T_amb"]


def robust_cells(df, cells, limit_K: float | None = None):
    """Separa sensores de célula coerentes dos que fogem da mediana (ver regra F07)."""
    from . import config
    if limit_K is None:
        limit_K = float(config.load("rules")["fisica"]["celula_outlier_K"])
    sub = df[cells]
    dev = sub.sub(sub.median(axis=1), axis=0).median()
    good = [c for c in cells if abs(dev[c]) <= limit_K and sub[c].notna().any()]
    bad = [c for c in cells if c not in good and sub[c].notna().any()]
    return (good or cells), bad


def _tr(e, sig, **kw) -> Trace:
    info = schema.signal_info(sig)
    name = info.label + (" (?)" if info.confirmar else "")
    return Trace(name, e.df[sig].to_numpy(dtype=float), info.unit, **kw)


def build(rep: Report, smooth_s: float = 30.0) -> list[Panel]:
    e = rep.ensaio
    panels: list[Panel] = []

    p = Panel("laco", "Temperaturas do laço", "°C")
    p.traces = [_tr(e, s, dash=(s == "T_amb")) for s in LOOP if e.has(s)]
    if p.traces:
        panels.append(p)

    cells = schema.cell_columns(e.df)
    p = Panel("bateria", "Bateria / tanque", "°C")
    if len(cells) >= 3:
        good, bad = robust_cells(e.df, cells)
        sub = e.df[good].where((e.df[good] > -30) & (e.df[good] < 95))
        nome = "Células (mín–máx)" + (f", sem {', '.join(c.replace('T_cell_', 'BT') for c in bad)}" if bad else "")
        p.band = (nome, sub.min(axis=1).to_numpy(), sub.max(axis=1).to_numpy())
        p.traces.append(Trace("Células (mediana)", sub.median(axis=1).to_numpy(), "°C"))
    for s in sorted(c for c in e.df.columns if c.startswith("T_plate_")) + \
            ["T_tank_diag_L", "T_tank_diag_C", "T_tank_diag_P", "T_bat_ctrl"]:
        if e.has(s):
            p.traces.append(_tr(e, s, dash=s.startswith("T_plate")))
    if p.traces or p.band:
        panels.append(p)

    p = Panel("atuadores", "Atuadores e vazão", "%", y2label="L/min  |  Hz")
    for s in ("duty_pct", "valve_pct"):
        if e.has(s):
            p.traces.append(_tr(e, s))
    for s in ("flow_lpm", "flow_tank_lpm", "flow_cp_set_lpm", "pump_hz"):
        if e.has(s):
            p.traces.append(_tr(e, s, axis="y2", dash=(s in ("pump_hz", "flow_cp_set_lpm"))))
    if p.traces:
        panels.append(p)

    p = Panel("calor", f"Trocas de calor (média móvel {smooth_s:.0f} s)", "W", y2label="kJ acumulado")
    t = e.df["t_s"].to_numpy()
    for el in rep.elements.values():
        name = el.label + (" (?)" if el.confirmar else "")
        p.traces.append(Trace(name, el.Q.to_numpy(dtype=float), "W"))
        q = np.nan_to_num(el.Q.to_numpy(dtype=float))
        cum = np.concatenate([[0], np.cumsum(0.5 * (q[1:] + q[:-1]) * np.diff(t))]) / 1000
        p.traces.append(Trace(f"{name}, energia", cum, "kJ", dash=True, axis="y2"))
    exp = heat.heater_expected_W(e)
    if exp is not None and rep.elements:
        p.traces.append(Trace("Aquecedor: duty × P nominal", heat.smooth(exp, t, smooth_s).to_numpy(), "W", dash=True))
    for b in rep.balances.values():
        p.traces.append(Trace(f"Resíduo: {b.label}", b.residual.to_numpy(dtype=float), "W", dash=True))
    if p.traces:
        panels.append(p)

    p = Panel("eletrico", "Elétrico", "V", y2label="A  |  %")
    for s in ("V_mod", "V_pack_orion", "V_source"):
        if e.has(s):
            p.traces.append(_tr(e, s))
    for s in ("I_bat", "soc_pct"):
        if e.has(s):
            p.traces.append(_tr(e, s, axis="y2", dash=(s == "soc_pct")))
    if p.traces:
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
