"""Alinhamento temporal entre arquivos do mesmo ensaio.

O LabVIEW grava só um contador relativo (TickTime). O Orion grava data e hora.
Quando não há relógio comum, estimamos o atraso pela correlação cruzada da
tensão do pack medida pelos dois sistemas.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class SyncResult:
    offset_s: float        # t_aux + offset_s = t_primário
    corr: float            # correlação das variações no atraso escolhido (nan se só relógio)
    method: str            # "relogio" | "relogio+correlacao" | "correlacao" | "nenhum"
    peak_ratio: float = float("nan")   # pico escolhido / segundo melhor pico (>1,5 = inequívoco)
    sinal: str = ""                    # sinal usado na correlação
    texto: str = ""                    # descrição pronta (dataset unificado)
    base: str = ""                     # fonte com que foi comparada

    @property
    def reliable(self) -> bool:
        from . import config
        thr = float((config.load("leitura").get("sincronizar") or {}).get("razao_pico_min", 1.5))
        return self.method.startswith("relogio") or (self.method == "correlacao" and self.peak_ratio >= thr)

    def describe(self) -> str:
        if self.texto:
            return self.texto
        if self.method == "nenhum":
            return "não alinhada"
        if self.method == "relogio":
            return f"pelo relógio dos arquivos ({self.offset_s:+.0f} s)"
        com = f" com {self.base}" if self.base else ""
        return (f"pela variação de {self.sinal or 'um sinal'}{com} ({self.offset_s:+.0f} s; "
                f"{'confiável' if self.reliable else 'incerto'}: pico {self.peak_ratio:.1f}×, r = {self.corr:.2f})")


def _grid(t, v, dt):
    ok = np.isfinite(t) & np.isfinite(v)
    t, v = t[ok], v[ok]
    if len(t) < 10:
        return None, None
    g = np.arange(t[0], t[-1], dt)
    return g, np.interp(g, t, v)


def xcorr_offset(t_ref, v_ref, t_aux, v_aux, dt: float = 2.0, min_overlap: float = 0.3,
                 center_s: float | None = None, max_shift_s: float | None = None) -> SyncResult:
    """Atraso que melhor sobrepõe v_aux(t) a v_ref(t).

    Com center_s/max_shift_s a busca fica restrita a center_s ± max_shift_s
    (usado para refinar um alinhamento aproximado vindo do relógio)."""
    g1, a = _grid(np.asarray(t_ref, float), np.asarray(v_ref, float), dt)
    g2, b = _grid(np.asarray(t_aux, float), np.asarray(v_aux, float), dt)
    if g1 is None or g2 is None or np.std(a) == 0 or np.std(b) == 0:
        return SyncResult(0.0, float("nan"), "nenhum")
    # correlaciona as variações (degraus de corrente), não os níveis: os níveis
    # das duas medições de tensão derivam de forma diferente e enganam a busca
    a, b = np.diff(a, prepend=a[0]), np.diff(b, prepend=b[0])
    a = np.clip(a, -5 * np.std(a), 5 * np.std(a)) if np.std(a) > 0 else a
    b = np.clip(b, -5 * np.std(b), 5 * np.std(b)) if np.std(b) > 0 else b
    # sem variações de verdade (ex. rampa perfeita, sinal constante): nada para alinhar
    tol = 1e-9 * max(1.0, float(np.nanmax(np.abs(v_ref))), float(np.nanmax(np.abs(v_aux))))
    if any(np.std(x) <= max(tol, 0.05 * abs(np.mean(x))) for x in (a, b)):
        return SyncResult(0.0, float("nan"), "nenhum")
    a0, b0 = a - a.mean(), b - b.mean()
    n = len(a0) + len(b0) - 1
    nfft = 1 << (n - 1).bit_length()
    c = np.fft.irfft(np.fft.rfft(a0, nfft) * np.conj(np.fft.rfft(b0, nfft)), nfft)
    c = np.concatenate([c[-(len(b0) - 1):], c[: len(a0)]]) if len(b0) > 1 else c[: len(a0)]
    lags = np.arange(-(len(b0) - 1), len(a0))
    # normaliza pelo número de pontos sobrepostos, para não favorecer atrasos centrais
    overlap = np.minimum(len(a0), lags + len(b0)) - np.maximum(0, lags)
    shortest = min(len(a0), len(b0))
    valid = overlap >= max(10, min_overlap * shortest)
    if not valid.any():
        return SyncResult(0.0, float("nan"), "nenhum")
    if center_s is not None and max_shift_s is not None:
        offs = g1[0] + lags * dt - g2[0]
        valid &= np.abs(offs - center_s) <= max_shift_s
        if not valid.any():
            return SyncResult(0.0, float("nan"), "nenhum")
    score = np.where(valid, c / np.maximum(overlap, 1), -np.inf)
    best_corr, best_lag = -np.inf, 0
    for k in np.argsort(score)[-8:]:
        lag = lags[k]
        i0, j0 = max(0, lag), max(0, -lag)
        m = int(overlap[k])
        if m < 10:
            continue
        with np.errstate(invalid="ignore", divide="ignore"):
            r = np.corrcoef(a[i0:i0 + m], b[j0:j0 + m])[0, 1]
        if np.isfinite(r) and r > best_corr:
            best_corr, best_lag = r, lag
    offset = g1[0] + best_lag * dt - g2[0]
    far = valid & (np.abs(lags - best_lag) * dt > 120)
    best_score = score[lags == best_lag][0]
    second = np.max(score[far]) if far.any() else 0.0
    ratio = float(best_score / second) if second > 0 else float("inf")
    return SyncResult(float(offset), float(best_corr), "correlacao", ratio)
