"""Execução das verificações de um ensaio.

Nenhuma regra está escrita aqui: todas vêm do perfil (arquivo YAML) e são
avaliadas pelos tipos genéricos de rules.py. Uma regra que não tem os sinais
de que precisa não roda (aparece como "não avaliada", com o motivo).
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from . import config, heat, schema
from .model import Ensaio

NIVEIS = ("erro", "aviso", "info")


@dataclass
class Alert:
    nivel: str                 # erro | aviso | info
    categoria: str             # qualidade | fisica | balanco | leitura
    codigo: str
    titulo: str
    detalhe: str = ""
    sinais: list[str] = field(default_factory=list)
    t_ini: float | None = None
    t_fim: float | None = None

    def as_dict(self) -> dict:
        return {
            "nivel": self.nivel, "categoria": self.categoria, "codigo": self.codigo,
            "titulo": self.titulo, "detalhe": self.detalhe, "sinais": ", ".join(self.sinais),
            "t_ini_min": None if self.t_ini is None else round(self.t_ini / 60, 2),
            "t_fim_min": None if self.t_fim is None else round(self.t_fim / 60, 2),
        }


@dataclass
class Context:
    e: Ensaio
    cfg: dict
    elements: dict
    balances: dict
    cfg_thermal: dict = field(default_factory=dict)

    @property
    def df(self) -> pd.DataFrame:
        return self.e.df

    @property
    def t(self) -> np.ndarray:
        return self.e.df["t_s"].to_numpy()


@dataclass
class RuleRun:
    nome: str
    avaliada: bool
    alertas: list[Alert]
    codigo: str = ""
    origem: str = "programa"       # programa | usuario
    motivo: str = ""               # por que não foi avaliada


class NotApplicable(Exception):
    """A regra não se aplica a este ensaio (faltam sinais)."""


def need(ctx: Context, *cols):
    if not ctx.e.has(*cols):
        raise NotApplicable(", ".join(c for c in cols if not ctx.e.has(c)))


# ------------------------------------------------------------------ utilidades
def intervals(mask, t, min_dur: float = 0.0, join_gap: float = 0.0) -> list[tuple[float, float]]:
    """Trechos contínuos onde mask é verdadeira, com duração mínima."""
    m = np.asarray(mask, bool)
    t = np.asarray(t, float)
    if not m.any():
        return []
    d = np.diff(np.concatenate([[0], m.astype(int), [0]]))
    starts, ends = np.where(d == 1)[0], np.where(d == -1)[0] - 1
    segs = [[t[s], t[e]] for s, e in zip(starts, ends)]
    if join_gap > 0:
        merged = [segs[0]]
        for s in segs[1:]:
            if s[0] - merged[-1][1] <= join_gap:
                merged[-1][1] = s[1]
            else:
                merged.append(s)
        segs = merged
    return [(a, b) for a, b in segs if b - a >= min_dur]


def n_window(t, seconds: float) -> int:
    dt = float(np.nanmedian(np.diff(t))) if len(t) > 2 else 1.0
    return max(2, int(round(seconds / max(dt, 1e-6))))


def label(sig: str) -> str:
    return schema.signal_info(sig).label


def fmt_min(t: float) -> str:
    return f"{t / 60:.1f} min"


def summarize_intervals(segs, limit=3) -> str:
    txt = "; ".join(f"{fmt_min(a)}–{fmt_min(b)}" for a, b in segs[:limit])
    if len(segs) > limit:
        txt += f" e mais {len(segs) - limit}"
    return txt


def _alerts_from_segments(segs, **kw) -> list[Alert]:
    """Um alerta por trecho (até 5); o resto vira um alerta-resumo."""
    out = [Alert(t_ini=a, t_fim=b, **kw) for a, b in segs[:5]]
    if len(segs) > 5:
        extra = dict(kw)
        extra["detalhe"] = (kw.get("detalhe", "") + f" (+{len(segs) - 5} trechos semelhantes)").strip()
        out.append(Alert(t_ini=segs[5][0], t_fim=segs[-1][1], **extra))
    return out


# ================================================================== execução
@dataclass
class Report:
    ensaio: Ensaio
    elements: dict
    balances: dict
    runs: list[RuleRun]
    perfil: str = ""

    @property
    def alerts(self) -> list[Alert]:
        order = {n: i for i, n in enumerate(NIVEIS)}
        al = [a for r in self.runs for a in r.alertas]
        return sorted(al, key=lambda a: (order.get(a.nivel, 9), a.t_ini if a.t_ini is not None else -1))

    def count(self, nivel: str) -> int:
        return sum(a.nivel == nivel for a in self.alerts)

    def alerts_frame(self) -> pd.DataFrame:
        return pd.DataFrame([a.as_dict() for a in self.alerts])


def make_context(e: Ensaio, prof, smooth_s: float = 30.0) -> Context:
    thermal = prof.thermal()
    elements = heat.compute_elements(e, smooth_s=smooth_s, cfg=thermal)
    balances = heat.compute_balances(e, elements, cfg=thermal)
    return Context(e, prof.parametros, elements, balances, thermal)


def evaluator(ctx: Context, prof):
    from . import expr
    return expr.Evaluator(ctx.e, ctx.elements, ctx.cfg_thermal, prof.parametros, prof.variaveis, ctx.balances)


def run_rule(ctx: Context, r: dict, ev) -> RuleRun:
    from . import rules
    nome, codigo = str(r.get("nome", "")), str(r.get("id", "?"))
    try:
        return RuleRun(nome, True, rules.run_rule(r, ctx, ev) or [], codigo)
    except NotApplicable as ex:
        return RuleRun(nome, False, [], codigo, motivo=str(ex))
    except Exception as ex:  # noqa: BLE001 - uma regra com defeito não derruba o painel
        return RuleRun(nome, True, [Alert("aviso", "leitura", "X00", f"Falha na regra {codigo} ({nome})",
                                          str(ex))], codigo)


def run(e: Ensaio, smooth_s: float = 30.0, perfil=None) -> Report:
    """Roda as regras do perfil (objeto Profile, nome, ou None = automático)."""
    from . import profiles
    prof = perfil if isinstance(perfil, profiles.Profile) else profiles.select(e.name, e.family, perfil)
    ctx = make_context(e, prof, smooth_s)
    ev = evaluator(ctx, prof)
    runs = [run_rule(ctx, r, ev) for r in prof.regras if isinstance(r, dict) and r.get("ativa", True) is not False]
    return Report(e, ctx.elements, ctx.balances, runs, prof.nome)


def summary(rep: Report) -> dict:
    e = rep.ensaio
    df = e.df
    s = {
        "ensaio": e.name, "tipo": e.family, "pasta": str(e.ref.folder),
        "inicio": e.t0.isoformat(sep=" ", timespec="seconds") if e.t0 else "",
        "duracao_min": round(e.duration_s / 60, 1), "passo_s": round(e.dt_s, 3), "amostras": len(df),
        "erros": rep.count("erro"), "avisos": rep.count("aviso"), "perfil": rep.perfil,
    }
    s.update({f"nome_{k}": v for k, v in e.meta.items() if k not in ("serie", "numero")})
    for sig in ("duty_pct", "valve_pct", "flow_lpm", "flow_tank_lpm", "pump_hz", "T_amb", "I_bat"):
        if e.has(sig):
            s[f"{sig}_min"] = round(float(df[sig].min()), 2)
            s[f"{sig}_max"] = round(float(df[sig].max()), 2)
    cells = schema.cell_columns(df)
    if cells:
        s["T_celulas_max"] = round(float(df[cells].max().max()), 2)
    for k, el in rep.elements.items():
        s[f"E_{k}_kJ"] = round(el.energy_kJ(df["t_s"]), 1)
    return s
