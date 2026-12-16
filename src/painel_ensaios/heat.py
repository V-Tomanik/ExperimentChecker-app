"""Trocas de calor: Q = m_dot * cp * dT para cada elemento configurado."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from . import config
from .model import Ensaio


# ------------------------------------------------------------------ fluido
def fluid_props(T_C):
    """Densidade [kg/m3] e cp [J/kg K] do glicol 50/50 na temperatura T."""
    f = config.load("thermal")["fluid"]
    T = np.asarray(T_C, dtype=float)
    rho = np.full_like(T, f["rho_const"], dtype=float) if f.get("rho_const") else np.interp(T, f["T_C"], f["rho"])
    cp = np.full_like(T, f["cp_const"], dtype=float) if f.get("cp_const") else np.interp(T, f["T_C"], f["cp"])
    return rho, cp


def capacity_rate(flow_lpm, T_C):
    """m_dot * cp [W/K] a partir da vazão volumétrica [L/min]."""
    rho, cp = fluid_props(T_C)
    return np.asarray(flow_lpm, float) / 60000.0 * rho * cp


# ------------------------------------------------------------------ elementos
@dataclass
class Element:
    key: str
    label: str
    T_in: str
    T_out: str
    flow: str
    confirmar: bool
    Q: pd.Series             # W, calor ganho pelo fluido
    dT: pd.Series            # K

    def energy_kJ(self, t_s) -> float:
        q = self.Q.to_numpy()
        ok = np.isfinite(q)
        if ok.sum() < 2:
            return float("nan")
        return float(np.trapezoid(q[ok], np.asarray(t_s)[ok]) / 1000.0)


def smooth(series: pd.Series, t_s, window_s: float) -> pd.Series:
    dt = float(np.nanmedian(np.diff(np.asarray(t_s)))) if len(series) > 2 else 1.0
    n = max(1, int(round(window_s / max(dt, 1e-6))))
    return series.rolling(n, center=True, min_periods=max(1, n // 3)).mean()


def compute_elements(e: Ensaio, smooth_s: float = 0.0, cfg: dict | None = None) -> dict[str, Element]:
    cfg = cfg or config.load("thermal")
    out = {}
    for key, spec in cfg.get("elements", {}).items():
        fams = spec.get("familias")
        if fams and e.family not in fams:
            continue
        if spec.get("so_com_bateria") and e.meta.get("com_bateria") is False:
            continue
        cols = (spec["T_in"], spec["T_out"], spec["flow"])
        if not e.has(*cols):
            continue
        Tin, Tout, flow = (e.df[c] for c in cols)
        dT = Tout - Tin
        Tm = (Tin + Tout) / 2
        Q = pd.Series(capacity_rate(flow.clip(lower=0), Tm) * dT.to_numpy(), index=e.df.index)
        if smooth_s:
            Q = smooth(Q, e.df["t_s"], smooth_s)
        out[key] = Element(key, spec.get("label", key), *cols, bool(spec.get("confirmar", False)), Q, dT)
    return out


@dataclass
class Balance:
    key: str
    label: str
    residual: pd.Series      # W
    residual_kJ: float
    throughput_kJ: float     # soma dos |E| dos termos, para normalizar

    @property
    def residual_pct(self) -> float:
        if not self.throughput_kJ:
            return float("nan")
        return 100.0 * abs(self.residual_kJ) / (self.throughput_kJ / 2.0)


def compute_balances(e: Ensaio, elements: dict[str, Element], cfg: dict | None = None) -> dict[str, Balance]:
    cfg = cfg or config.load("thermal")
    out = {}
    t = e.df["t_s"]
    for key, spec in cfg.get("balances", {}).items():
        fams = spec.get("familias")
        if fams and e.family not in fams:
            continue
        terms = spec["terms"]
        if not all(k in elements for k in terms):
            continue
        res = sum(sign * elements[k].Q for k, sign in terms.items())
        energies = [elements[k].energy_kJ(t) for k in terms]
        thr = float(np.nansum(np.abs(energies)))
        el = Element(key, "", "", "", "", False, res, res)
        out[key] = Balance(key, spec.get("label", key), res, el.energy_kJ(t), thr)
    return out


def heater_expected_W(e: Ensaio, cfg: dict | None = None) -> pd.Series | None:
    if not e.has("duty_pct"):
        return None
    p = float((cfg or config.load("thermal"))["heater"]["nominal_W"])
    return e.df["duty_pct"].clip(0, 100) / 100.0 * p

