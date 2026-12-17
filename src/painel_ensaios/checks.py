"""Execução das verificações de um ensaio.

Nenhuma regra está escrita aqui: todas vêm do perfil (arquivo YAML) e são
avaliadas pelos tipos genéricos de rules.py. Uma regra que não tem os sinais
de que precisa não roda (aparece como "não avaliada", com o motivo).
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from . import config, schema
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
        txt += f" and {len(segs) - limit} more"
    return txt


def _alerts_from_segments(segs, **kw) -> list[Alert]:
    """Um alerta por trecho (até 5); o resto vira um alerta-resumo."""
    out = [Alert(t_ini=a, t_fim=b, **kw) for a, b in segs[:5]]
    if len(segs) > 5:
        extra = dict(kw)
        extra["detalhe"] = (kw.get("detalhe", "") + f" (+{len(segs) - 5} similar stretches)").strip()
        out.append(Alert(t_ini=segs[5][0], t_fim=segs[-1][1], **extra))
    return out


# ================================================================== execução
@dataclass
class Report:
    ensaio: Ensaio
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


def make_context(e: Ensaio, prof) -> Context:
    return Context(e, prof.parametros)


def evaluator(ctx: Context, prof):
    from . import expr
    return expr.Evaluator(ctx.e, prof.parametros, prof.variaveis)


def run_rule(ctx: Context, r: dict, ev) -> RuleRun:
    from . import rules
    nome, codigo = str(r.get("nome", "")), str(r.get("id", "?"))
    try:
        return RuleRun(nome, True, rules.run_rule(r, ctx, ev) or [], codigo)
    except NotApplicable as ex:
        return RuleRun(nome, False, [], codigo, motivo=str(ex))
    except Exception as ex:  # noqa: BLE001 - uma regra com defeito não derruba o painel
        return RuleRun(nome, True, [Alert("aviso", "leitura", "X00", f"Rule {codigo} failed ({nome})",
                                          str(ex))], codigo)


def run(e: Ensaio, perfil=None) -> Report:
    """Roda as regras do perfil (objeto Profile ou nome; None = Padrão)."""
    from . import profiles
    prof = perfil if isinstance(perfil, profiles.Profile) else profiles.get_or_default(perfil)
    ctx = make_context(e, prof)
    ev = evaluator(ctx, prof)
    runs = [run_rule(ctx, r, ev) for r in prof.regras if isinstance(r, dict) and r.get("ativa", True) is not False]
    return Report(e, runs, prof.nome)


# nomes das colunas em inglês no Excel e no relatório HTML
EN_COLS = {
    "ensaio": "test", "pasta": "folder", "descricao": "description", "importado": "imported", "fontes": "sources",
    "inicio": "start", "duracao_min": "duration_min", "passo_s": "step_s", "amostras": "samples",
    "com_bateria": "with_battery", "erros": "errors", "avisos": "warnings", "perfil": "profile",
    "falha_leitura": "read_failure", "nivel": "level", "categoria": "category", "codigo": "code",
    "titulo": "title", "detalhe": "detail", "sinais": "signals", "t_ini_min": "t_start_min",
    "t_fim_min": "t_end_min", "coluna": "column", "sinal": "signal", "como": "how", "regra": "rule",
    "avaliada": "evaluated", "alertas": "alerts", "arquivo": "file", "alinhamento": "alignment",
}


NIVEL_EN = {"erro": "error", "aviso": "warning", "info": "info"}
CATEGORIA_EN = {"qualidade": "quality", "fisica": "physics", "leitura": "reading", "usuario": "user"}


def en_val(col, v):
    """Valor como aparece para o usuário (nível e categoria em inglês)."""
    if col == "nivel":
        return NIVEL_EN.get(v, v)
    if col == "categoria":
        return CATEGORIA_EN.get(v, v)
    return v


def em_ingles(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    for c in ("nivel", "categoria"):
        if c in df:
            df[c] = df[c].map(lambda v, c=c: en_val(c, v))
    return df.rename(columns=lambda c: EN_COLS.get(c, c))


def summary(rep: Report) -> dict:
    """Uma linha do resumo Excel: dados do ensaio e mín/máx dos sinais de graficos.yaml › resumo."""
    e = rep.ensaio
    df = e.df
    s = {
        "ensaio": e.name, "pasta": str(e.ref.folder),
        "descricao": str((e.receita or {}).get("descricao") or ""),
        "importado": "yes" if e.dataset_unificado is not None else "no",
        "fontes": ", ".join(e.fontes),
        "inicio": e.t0.isoformat(sep=" ", timespec="seconds") if e.t0 else "",
        "duracao_min": round(e.duration_s / 60, 1), "passo_s": round(e.dt_s, 3), "amostras": len(df),
        "com_bateria": "yes" if e.com_bateria else "no",
        "erros": rep.count("erro"), "avisos": rep.count("aviso"), "perfil": rep.perfil,
    }
    for sig in config.load("graficos").get("resumo") or []:
        if e.has(sig):
            s[f"{sig}_min"] = round(float(df[sig].min()), 2)
            s[f"{sig}_max"] = round(float(df[sig].max()), 2)
    return s
