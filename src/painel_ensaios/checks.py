"""Motor de regras: verifica qualidade do dado, coerência física e balanços.

Cada regra é uma função ``regra(ctx) -> list[Alert]`` registrada com
``@rule``. Os limites vêm de config/rules.yaml. Uma regra que não tem os
sinais de que precisa simplesmente não roda (e aparece como "não avaliada").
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
    expected: dict = field(default_factory=dict)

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


_RULES: list[tuple[str, callable]] = []


class NotApplicable(Exception):
    """A regra não se aplica a este ensaio (faltam sinais)."""


def rule(codigo: str, nome: str):
    def deco(fn):
        _RULES.append((codigo, nome, fn))
        return fn
    return deco


# Descrição das regras do programa: o que verificam e quais limites usam
# (chaves de config/rules.yaml, editáveis no perfil).
BUILTIN_INFO = {
    "L01": ("Notas de leitura e alinhamento (L01–L03).", []),
    "Q01": ("Os sinais esperados para o tipo de ensaio existem.", ["sinais_esperados"]),
    "Q02": ("Valores sentinela (ex. 9,9e37 = termopar aberto) foram encontrados e removidos.", []),
    "Q03": ("Colunas praticamente sempre zeradas.", ["qualidade.coluna_zerada_frac"]),
    "Q04": ("Buracos no tempo e tempo voltando (Q04/Q05).",
            ["qualidade.buraco_tempo_fator", "qualidade.buraco_tempo_min_s"]),
    "Q06": ("Valores fora da faixa física por grupo/sinal.", ["qualidade.faixas"]),
    "Q07": ("Saltos de temperatura rápidos demais (picos).", ["qualidade.salto_temperatura_K_s"]),
    "Q08": ("Sensor travado: sem variação por muito tempo.",
            ["qualidade.sensor_travado_min", "qualidade.sensor_travado_tol"]),
    "Q09": ("T ambiente medida vs. TA do nome do ensaio.", ["qualidade.tamb_tol_K"]),
    "Q10": ("Medidor de vazão constante no mínimo (0 V, sem leitura).",
            ["fisica.vazao_constante_std", "fisica.vazao_min_lpm"]),
    "F01": ("Duty ligado mas a saída do aquecedor não sobe.",
            ["fisica.duty_min_pct", "fisica.duty_janela_s", "fisica.aquecedor_resposta_min", "fisica.vazao_min_lpm"]),
    "F02": ("Calor medido no aquecedor vs. duty × potência nominal.",
            ["fisica.aquecedor_razao_faixa", "fisica.duty_min_pct", "fisica.duty_janela_s"]),
    "F03": ("ΔT no aquecedor com duty 0 (offset entre sensores?).",
            ["fisica.aquecedor_desligado_dT_K", "fisica.vazao_min_lpm"]),
    "F04": ("Bomba ligada sem vazão medida.", ["fisica.bomba_ligada_hz", "fisica.vazao_min_lpm"]),
    "F05": ("Válvula do chiller aberta sem queda de temperatura no laço.",
            ["fisica.valvula_aberta_pct", "fisica.valvula_janela_s", "fisica.valvula_dT_min_K"]),
    "F06": ("Sensores do laço discordam em repouso (offset).",
            ["fisica.offset_isotermico_K", "fisica.offset_janela_min", "fisica.offset_estabilidade_K_min"]),
    "F07": ("Célula fora do padrão e dispersão entre células (F07/F08).",
            ["fisica.celula_outlier_K", "fisica.celula_dispersao_K"]),
    "F09": ("Sentido do calor na cold plate (entrada/saída trocadas?).", ["fisica.cold_plate_sinal_tol_K"]),
    "F10": ("Erros registrados pelo BMS Orion.", []),
    "F11": ("Circulação real (pela temperatura de entrada) vs. medidor de vazão.",
            ["fisica.circ_subida_celulas_min_K", "fisica.circ_Tin_variacao_K", "fisica.circ_frac_parado",
             "fisica.circ_frac_circula"]),
    "B01": ("Balanços de energia definidos no calor (resíduo).",
            ["balanco.residuo_aviso_pct", "balanco.residuo_erro_pct", "balanco.energia_min_kJ"]),
}


def builtin_rules() -> list[tuple[str, str, str, list[str]]]:
    """(código, nome, descrição, limites) de cada regra do programa."""
    return [(c, n, *BUILTIN_INFO.get(c, ("", []))) for c, n, _ in _RULES]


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


EXPECTED = {
    "labview": ["duty_pct", "valve_pct", "flow_lpm", "T_heater_out", "T_return", "T_cp_in", "T_cp_out"],
    "legacy": ["duty_pct", "valve_pct", "flow_lpm"],
    "logger": ["flow_lpm", "T_cp_in", "T_cp_out"],
    "hil": ["duty_pct", "flow_lpm", "flow_tank_lpm", "T_heater_out", "T_cp_in", "T_cp_out", "T_tank_in", "T_tank_out"],
}
NONZERO_EXPECTED = ("flow_lpm", "flow_tank_lpm", "I_bat", "V_mod", "pump_hz")


# ================================================================== QUALIDADE
@rule("L01", "Notas de leitura")
def r_leitura(ctx):
    out = [Alert("info", "leitura", "L01", n) for n in ctx.e.notes]
    for name, s in ctx.e.syncs.items():
        if s.method == "correlacao" and not s.reliable:
            out.append(Alert("aviso", "leitura", "L02", f"Alinhamento incerto com {name}",
                             f"Atraso escolhido {s.offset_s:.0f} s, mas o pico de correlação é pouco destacado "
                             f"(razão {s.peak_ratio:.2f}); confira antes de usar esses sinais."))
    for m in ctx.e.orion_errors:
        out.append(Alert("aviso", "leitura", "L03", "Erro registrado pelo Orion", m))
    return out


@rule("Q01", "Sinais esperados")
def r_expected(ctx):
    exp = ctx.expected if ctx.expected else EXPECTED
    miss = [s for s in exp.get(ctx.e.family, []) if not ctx.e.has(s)]
    if ctx.e.meta.get("com_bateria") is False:
        miss = [s for s in miss if s not in ("T_cp_in", "T_cp_out")]
    return [Alert("aviso", "qualidade", "Q01", "Sinais esperados ausentes",
                  ", ".join(label(s) for s in miss), miss)] if miss else []


@rule("Q02", "Valores sentinela")
def r_sentinel(ctx):
    out, n = [], len(ctx.df)
    for sig, k in ctx.e.sentinels.items():
        frac = k / max(n, 1)
        if frac > 0.99:
            out.append(Alert("aviso", "qualidade", "Q02", f"{label(sig)} sem leitura no ensaio inteiro",
                             "Valor 9,9e37 (sensor aberto ou desconectado).", [sig]))
        else:
            out.append(Alert("aviso", "qualidade", "Q02", f"{label(sig)} com leituras inválidas",
                             f"{k} amostras ({100 * frac:.1f}%) com 9,9e37 foram descartadas.", [sig]))
    return out


@rule("Q03", "Colunas zeradas")
def r_zero(ctx):
    thr = ctx.cfg["qualidade"]["coluna_zerada_frac"]
    out = []
    for sig in [c for c in ctx.df.columns if c in NONZERO_EXPECTED or c.startswith("T_")]:
        v = ctx.df[sig].dropna()
        if len(v) and (v == 0).mean() >= thr:
            nivel = "erro" if sig in ("flow_lpm", "flow_tank_lpm") else "aviso"
            out.append(Alert(nivel, "qualidade", "Q03", f"{label(sig)} sempre zero",
                             "A coluna existe mas não registrou nada (canal desligado ou sinal em outra coluna).",
                             [sig]))
    return out


@rule("Q04", "Tempo")
def r_time(ctx):
    q = ctx.cfg["qualidade"]
    t = ctx.t
    dt = np.diff(t)
    out = []
    if len(dt) == 0:
        return [Alert("erro", "qualidade", "Q04", "Ensaio sem amostras")]
    back = int((dt <= 0).sum())
    if back:
        out.append(Alert("erro", "qualidade", "Q04", "Tempo não crescente",
                         f"{back} amostras com tempo repetido ou voltando (reinício do contador?)."))
    med = float(np.median(dt[dt > 0])) if (dt > 0).any() else 0
    gap = np.where(dt > max(q["buraco_tempo_fator"] * med, q["buraco_tempo_min_s"]))[0]
    for i in gap[:5]:
        out.append(Alert("aviso", "qualidade", "Q05", "Buraco na aquisição",
                         f"{dt[i]:.0f} s sem dados (passo normal {med:.2f} s).", [], t[i], t[i + 1]))
    if len(gap) > 5:
        out.append(Alert("aviso", "qualidade", "Q05", "Buraco na aquisição", f"Mais {len(gap) - 5} buracos."))
    return out


def _range_for(sig: str, faixas: dict):
    if sig in faixas:
        return faixas[sig]
    if sig.startswith("T_"):
        return faixas.get("temperatura")
    return None


@rule("Q06", "Faixa física")
def r_range(ctx):
    faixas = ctx.cfg["qualidade"]["faixas"]
    out = []
    for sig in ctx.df.columns:
        lim = _range_for(sig, faixas)
        if lim is None:
            continue
        v = ctx.df[sig].to_numpy()
        bad = np.isfinite(v) & ((v < lim[0]) | (v > lim[1]))
        if bad.any():
            segs = intervals(bad, ctx.t, 0, join_gap=60)
            frac = 100 * bad.sum() / max(np.isfinite(v).sum(), 1)
            out.append(Alert("erro", "qualidade", "Q06", f"{label(sig)} fora da faixa física",
                             f"{int(bad.sum())} amostras ({frac:.1f}%) entre {np.nanmin(v[bad]):.4g} e "
                             f"{np.nanmax(v[bad]):.4g} (faixa {lim[0]}–{lim[1]}): {summarize_intervals(segs)}.",
                             [sig], segs[0][0], segs[-1][1]))
    return out


@rule("Q07", "Picos em temperatura")
def r_spike(ctx):
    thr = ctx.cfg["qualidade"]["salto_temperatura_K_s"]
    out = []
    t = ctx.t
    for sig in schema.temperature_columns(ctx.df):
        v = ctx.df[sig].to_numpy()
        with np.errstate(invalid="ignore", divide="ignore"):
            rate = np.abs(np.diff(v) / np.diff(t))
        bad = np.concatenate([[False], np.nan_to_num(rate) > thr])
        if bad.sum() == 0:
            continue
        segs = intervals(bad, t, 0, join_gap=30)
        out.append(Alert("aviso", "qualidade", "Q07", f"Saltos bruscos em {label(sig)}",
                         f"{int(bad.sum())} variações acima de {thr} K/s ({summarize_intervals(segs)}).",
                         [sig], segs[0][0], segs[-1][1]))
    return out


@rule("Q08", "Sensor travado")
def r_flat(ctx):
    q = ctx.cfg["qualidade"]
    win = q["sensor_travado_min"] * 60
    t = ctx.t
    if t[-1] - t[0] < 2 * win:
        return []
    n = n_window(t, win)
    out = []
    cands = [c for c in ctx.df.columns if c.startswith("T_") or c in ("flow_lpm", "flow_tank_lpm", "V_mod", "p_in_bar", "p_out_bar")]
    for sig in cands:
        s = ctx.df[sig]
        if s.notna().mean() < 0.5 or (s.dropna() == 0).mean() > 0.99:
            continue
        rng = s.rolling(n, min_periods=n).max() - s.rolling(n, min_periods=n).min()
        flat = (rng <= q["sensor_travado_tol"]).to_numpy()
        if flat.any():
            # marca a janela inteira, não só o fim
            idx = np.where(flat)[0]
            mask = np.zeros(len(s), bool)
            for i in idx:
                mask[max(0, i - n + 1): i + 1] = True
            segs = intervals(mask, t, win)
            if segs:
                total = sum(b - a for a, b in segs)
                out.append(Alert("aviso", "qualidade", "Q08", f"{label(sig)} travado",
                                 f"Valor idêntico por {total / 60:.0f} min no total ({summarize_intervals(segs)}): "
                                 "sensor travado, ou a coluna guarda um setpoint e não uma medição.",
                                 [sig], segs[0][0], segs[-1][1]))
    return out


@rule("Q09", "Temperatura ambiente vs. nome do ensaio")
def r_tamb(ctx):
    ta = ctx.e.meta.get("TA")
    need(ctx, "T_amb")
    try:
        ta = float(ta)
    except (TypeError, ValueError):
        raise NotApplicable("TA não está no nome")
    med = float(ctx.df["T_amb"].median())
    tol = ctx.cfg["qualidade"].get("tamb_tol_K", 3.0)
    if abs(med - ta) > tol:
        return [Alert("aviso", "qualidade", "Q09", "T ambiente medida difere do nome do ensaio",
                      f"Nome indica TA={ta:g} °C, mediana medida {med:.1f} °C.", ["T_amb"])]
    return []


# ================================================================== FÍSICA
def _heater_on_segments(ctx):
    f = ctx.cfg["fisica"]
    d = ctx.df["duty_pct"].to_numpy()
    flow = ctx.df["flow_lpm"].to_numpy() if ctx.e.has("flow_lpm") else np.full(len(d), np.nan)
    on = (d >= f["duty_min_pct"]) & ~(flow < f["vazao_min_lpm"])
    return intervals(on, ctx.t, f["duty_janela_s"])


@rule("F01", "Aquecedor ligado sem resposta")
def r_heater_response(ctx):
    need(ctx, "duty_pct", "T_heater_out")
    f = ctx.cfg["fisica"]
    t, df = ctx.t, ctx.df
    out = []
    el = next((v for k, v in ctx.elements.items() if k in ("heater", "hil_heater")), None)
    for a, b in _heater_on_segments(ctx):
        sel = (t >= a + (b - a) / 2) & (t <= b)     # segunda metade: já em regime
        before = (t >= a - 60) & (t < a)
        duty = float(np.nanmean(df["duty_pct"][sel]))
        if el is not None and ctx.e.has("flow_lpm"):
            C = heat.capacity_rate(df["flow_lpm"][sel], df[el.T_out][sel])
            dT_exp = float(np.nanmean(duty / 100 * ctx.cfg_thermal["heater"]["nominal_W"] / np.maximum(C, 1e-6)))
            dT_med = float(np.nanmean(el.dT[sel]))
            if dT_exp > 0.2 and dT_med < f["aquecedor_resposta_min"] * dT_exp:
                out.append(Alert("erro", "fisica", "F01", "Aquecedor ligado, mas a temperatura não sobe",
                                 f"Duty {duty:.0f}%: ΔT no aquecedor {dT_med:.2f} K, esperado ~{dT_exp:.2f} K.",
                                 ["duty_pct", el.T_in, el.T_out], a, b))
        else:
            rise = float(np.nanmean(df["T_heater_out"][sel])) - float(np.nanmean(df["T_heater_out"][before])) \
                if before.any() else np.nan
            if np.isfinite(rise) and rise < 0.2:
                out.append(Alert("erro", "fisica", "F01", "Aquecedor ligado, mas a saída não aquece",
                                 f"Duty {duty:.0f}%: saída do aquecedor variou {rise:+.2f} K.",
                                 ["duty_pct", "T_heater_out"], a, b))
    return out


@rule("F02", "Potência do aquecedor vs. duty")
def r_heater_ratio(ctx):
    need(ctx, "duty_pct", "flow_lpm")
    el = next((v for k, v in ctx.elements.items() if k in ("heater", "hil_heater")), None)
    if el is None:
        raise NotApplicable("elemento aquecedor")
    f = ctx.cfg["fisica"]
    lo, hi = f["aquecedor_razao_faixa"]
    t, df = ctx.t, ctx.df
    pnom = ctx.cfg_thermal["heater"]["nominal_W"]
    ratios = []
    for a, b in _heater_on_segments(ctx):
        sel = (t >= a + (b - a) / 2) & (t <= b)
        q = float(np.nanmean(el.Q[sel]))
        exp = float(np.nanmean(df["duty_pct"][sel])) / 100 * pnom
        if exp > 50:
            ratios.append((a, b, q / exp, q, exp))
    if not ratios:
        return []
    bad = [r for r in ratios if not lo <= r[2] <= hi]
    if not bad:
        return [Alert("info", "fisica", "F02", "Potência do aquecedor coerente com o duty",
                      f"Razão Q_medido/Q_nominal média {np.mean([r[2] for r in ratios]):.2f} em {len(ratios)} patamares.")]
    med = float(np.median([r[2] for r in bad]))
    extra = " A entrada do aquecedor ainda está a confirmar no thermal.yaml." if el.confirmar else ""
    return [Alert("aviso", "fisica", "F02", "Potência do aquecedor diferente do esperado",
                  f"Em {len(bad)} de {len(ratios)} patamares, Q_medido/(duty×{pnom:.0f} W) fora de {lo}–{hi} "
                  f"(mediana {med:.2f}). Ex.: {bad[0][3]:.0f} W medidos para {bad[0][4]:.0f} W esperados.{extra}",
                  ["duty_pct", el.T_in, el.T_out, "flow_lpm"], bad[0][0], bad[-1][1])]


@rule("F03", "ΔT no aquecedor desligado")
def r_heater_off(ctx):
    need(ctx, "duty_pct", "flow_lpm")
    el = next((v for k, v in ctx.elements.items() if k in ("heater", "hil_heater")), None)
    if el is None:
        raise NotApplicable("elemento aquecedor")
    f = ctx.cfg["fisica"]
    df = ctx.df
    off = (df["duty_pct"] <= 0.5) & (df["flow_lpm"] >= f["vazao_min_lpm"])
    dT = heat.smooth(el.dT, ctx.t, 120)
    bad = (off & (dT.abs() > f["aquecedor_desligado_dT_K"])).to_numpy()
    segs = intervals(bad, ctx.t, 300, join_gap=60)
    if not segs:
        return []
    return [Alert("aviso", "fisica", "F03", "Diferença de temperatura no aquecedor desligado",
                  f"|ΔT| > {f['aquecedor_desligado_dT_K']} K com duty 0 ({summarize_intervals(segs)}). "
                  "Pode ser offset entre os sensores, inércia térmica ou o sensor de entrada errado.",
                  [el.T_in, el.T_out], segs[0][0], segs[-1][1])]


@rule("F04", "Bomba ligada sem vazão")
def r_pump(ctx):
    need(ctx, "pump_hz", "flow_lpm")
    f = ctx.cfg["fisica"]
    df = ctx.df
    bad = ((df["pump_hz"] > f["bomba_ligada_hz"]) & (df["flow_lpm"] < f["vazao_min_lpm"])).to_numpy()
    segs = intervals(bad, ctx.t, 30)
    return _alerts_from_segments(segs, nivel="erro", categoria="fisica", codigo="F04",
                                 titulo="Bomba ligada, mas vazão nula",
                                 detalhe="Medidor de vazão sem leitura ou circuito bloqueado.",
                                 sinais=["pump_hz", "flow_lpm"])


@rule("F05", "Válvula do chiller aberta sem resfriamento")
def r_valve(ctx):
    need(ctx, "valve_pct", "T_return")
    f = ctx.cfg["fisica"]
    df, t = ctx.df, ctx.t
    duty = df["duty_pct"] if ctx.e.has("duty_pct") else pd.Series(0, index=df.index)
    open_ = (df["valve_pct"] >= f["valvula_aberta_pct"]) & (duty <= 0.5)
    if ctx.e.has("flow_lpm"):
        open_ &= df["flow_lpm"] >= f["vazao_min_lpm"]
    out = []
    for a, b in intervals(open_.to_numpy(), t, f["valvula_janela_s"]):
        sel = (t >= a) & (t <= b)
        T = df["T_return"][sel]
        drop = float(T.iloc[: max(2, len(T) // 10)].mean() - T.iloc[-max(2, len(T) // 10):].mean())
        cold = float(np.nanmean(df["T_hx_out"][sel])) if ctx.e.has("T_hx_out") else np.nan
        warmer = np.isnan(cold) or float(T.mean()) > cold + 2
        if drop < f["valvula_dT_min_K"] and warmer:
            out.append(Alert("aviso", "fisica", "F05", "Válvula do chiller aberta, mas o laço não esfria",
                             f"Válvula ≥{f['valvula_aberta_pct']}% por {(b - a) / 60:.0f} min e o retorno caiu só {drop:.2f} K.",
                             ["valve_pct", "T_return"], a, b))
    return out


def _loop_sensors(ctx):
    base = ["T_heater_out", "T_valve_in", "T_return"]
    if ctx.e.meta.get("com_bateria") is not False or ctx.e.family == "hil":
        base += ["T_cp_in", "T_cp_out"]
    return [s for s in base if ctx.e.has(s)]


@rule("F06", "Offset entre sensores em repouso")
def r_offset(ctx):
    f = ctx.cfg["fisica"]
    sens = _loop_sensors(ctx)
    if len(sens) < 3:
        raise NotApplicable("menos de 3 sensores no laço")
    df, t = ctx.df, ctx.t
    n = n_window(t, 60)
    stable = np.ones(len(df), bool)
    for s in sens:
        rate = df[s].diff(n).abs() / (df["t_s"].diff(n) / 60)
        stable &= (rate < f["offset_estabilidade_K_min"]).to_numpy()
    for act in ("duty_pct", "valve_pct"):
        if ctx.e.has(act):
            stable &= (df[act] <= 0.5).to_numpy()
    if ctx.e.has("flow_lpm"):
        stable &= (df["flow_lpm"] >= f["vazao_min_lpm"]).to_numpy()
    segs = intervals(stable, t, f["offset_janela_min"] * 60)
    if not segs:
        return []
    mask = np.zeros(len(df), bool)
    for a, b in segs:
        mask |= (t >= a) & (t <= b)
    sub = df.loc[mask, sens]
    ref = sub.median(axis=1)
    offs = {s: float((sub[s] - ref).median()) for s in sens}
    bad = {s: o for s, o in offs.items() if abs(o) > f["offset_isotermico_K"]}
    txt = ", ".join(f"{label(s)} {o:+.2f} K" for s, o in offs.items())
    tot = sum(b - a for a, b in segs) / 60
    if bad:
        return [Alert("aviso", "fisica", "F06", "Sensores do laço discordam em repouso",
                      f"Offsets em relação à mediana ({tot:.0f} min de repouso): {txt}.",
                      list(bad), segs[0][0], segs[-1][1])]
    return [Alert("info", "fisica", "F06", "Sensores do laço concordam em repouso",
                  f"Offsets ({tot:.0f} min de repouso): {txt}.", sens, segs[0][0], segs[-1][1])]


@rule("F07", "Células: sensor fora do padrão")
def r_cells(ctx):
    cells = schema.cell_columns(ctx.df)
    if len(cells) < 5:
        raise NotApplicable("sem temperaturas de célula")
    f = ctx.cfg["fisica"]
    sub = ctx.df[cells]
    med = sub.median(axis=1)
    dev = sub.sub(med, axis=0).median()
    out = []
    for c, d in dev.items():
        if abs(d) > f["celula_outlier_K"]:
            out.append(Alert("aviso", "fisica", "F07", f"{label(c)} sistematicamente fora do padrão",
                             f"Mediana {d:+.1f} K em relação às demais células: sensor mal fixado, defeito ou célula com problema.",
                             [c]))
    spread = (sub.max(axis=1) - sub.min(axis=1)).to_numpy()
    ok_cells = [c for c in cells if abs(dev[c]) <= f["celula_outlier_K"]]
    spread_ok = (ctx.df[ok_cells].max(axis=1) - ctx.df[ok_cells].min(axis=1)).to_numpy() if ok_cells else spread
    segs = intervals(spread_ok > f["celula_dispersao_K"], ctx.t, 60)
    if segs:
        out.append(Alert("aviso", "fisica", "F08", "Dispersão grande entre células",
                         f"Diferença máx-mín acima de {f['celula_dispersao_K']} K (sem contar sensores fora do padrão).",
                         ok_cells[:3], segs[0][0], segs[-1][1]))
    return out


@rule("F09", "Sentido do calor na cold plate")
def r_cp_sign(ctx):
    need(ctx, "T_cp_in", "T_cp_out", "flow_lpm")
    if ctx.e.meta.get("com_bateria") is False:
        raise NotApplicable("ensaio sem bateria")
    cells = schema.cell_columns(ctx.df)
    if len(cells) < 5:
        raise NotApplicable("sem temperaturas de célula")
    f = ctx.cfg["fisica"]
    df = ctx.df
    Tb = df[cells].median(axis=1)
    dT = heat.smooth(df["T_cp_out"] - df["T_cp_in"], ctx.t, 120)
    flowing = df["flow_lpm"] >= max(1.0, f["vazao_min_lpm"])
    bad = flowing & (Tb > df["T_cp_in"] + 2) & (dT < -f["cold_plate_sinal_tol_K"])
    bad2 = flowing & (Tb < df["T_cp_in"] - 2) & (dT > f["cold_plate_sinal_tol_K"])
    out = []
    for m, txt in ((bad, "a bateria está mais quente, mas o fluido sai mais frio do que entra"),
                   (bad2, "a bateria está mais fria, mas o fluido sai mais quente do que entra")):
        segs = intervals(m.to_numpy(), ctx.t, 300)
        if segs:
            out.append(Alert("aviso", "fisica", "F09", "ΔT da cold plate com sinal incoerente",
                             f"Na cold plate {txt} ({summarize_intervals(segs)}). Sensores trocados ou offset?",
                             ["T_cp_in", "T_cp_out"], segs[0][0], segs[-1][1]))
    return out


@rule("Q10", "Medidor de vazão sem leitura")
def r_flow_dead(ctx):
    need(ctx, "flow_lpm")
    f = ctx.cfg["fisica"]
    v = ctx.df["flow_lpm"].dropna()
    if len(v) < 10 or v.std() > f["vazao_constante_std"] or v.median() > f["vazao_min_lpm"]:
        return []
    return [Alert("aviso", "qualidade", "Q10", "Medidor de vazão sem leitura",
                  f"Vazão constante em {v.median():.2f} L/min o ensaio todo. −5 L/min corresponde a 0 V no medidor "
                  "(desligado ou desconectado): não indica vazão negativa.", ["flow_lpm"])]


@rule("F11", "Circulação real vs. medidor de vazão")
def r_circulation(ctx):
    """Compara o que o medidor diz com o que as temperaturas da cold plate mostram."""
    need(ctx, "T_cp_in", "T_cp_out")
    if ctx.e.meta.get("com_bateria") is False:
        raise NotApplicable("ensaio sem bateria")
    cells = schema.cell_columns(ctx.df)
    if len(cells) < 5:
        raise NotApplicable("sem temperaturas de célula")
    f = ctx.cfg["fisica"]
    df = ctx.df
    from .panels import robust_cells
    good, _ = robust_cells(df, cells)
    Tb = heat.smooth(df[good].median(axis=1), ctx.t, 300)
    Tin = heat.smooth(df["T_cp_in"], ctx.t, 300)
    dT = heat.smooth(df["T_cp_out"] - df["T_cp_in"], ctx.t, 300)
    subida_cel = float(Tb.max() - Tb.iloc[: max(3, len(Tb) // 20)].mean())
    if subida_cel < f["circ_subida_celulas_min_K"]:
        raise NotApplicable("as células quase não aquecem")
    var_in = float(Tin.max() - Tin.min())
    grad = float((Tb - Tin).max())
    dT_var = float(dT.quantile(0.95) - dT.quantile(0.05))
    # fluido parado: a entrada mal se move e as células se afastam dela quase tudo o que aquecem
    frac = grad / subida_cel
    parado = var_in < f["circ_Tin_variacao_K"] and frac > f["circ_frac_parado"]
    # circulação: a entrada acompanha o laço, ou o fluido leva o calor (células perto do fluido)
    circula = not parado and (var_in >= f["circ_Tin_variacao_K"] or frac < f["circ_frac_circula"])
    medidor = None
    if ctx.e.has("flow_lpm"):
        v = df["flow_lpm"].dropna()
        medidor = "sem leitura" if (v.median() <= f["vazao_min_lpm"]) else f"{v.median():.1f} L/min"
    cf = ctx.e.meta.get("CF")
    evid = (f"células subiram {subida_cel:.0f} K; entrada da cold plate variou {var_in:.1f} K; "
            f"ΔT na cold plate variou {dT_var:.1f} K (mediana {float(dT.median()):.1f} K); "
            f"célula − entrada chegou a {grad:.0f} K ({100 * grad / subida_cel:.0f}% da subida das células)")
    sig = ["flow_lpm", "T_cp_in", "T_cp_out"]
    if circula and medidor == "sem leitura":
        return [Alert("erro", "fisica", "F11", "Há sinais de circulação, mas o medidor de vazão não registra",
                      f"Provável defeito ou desconexão do medidor: {evid}.", sig)]
    if parado:
        if medidor not in (None, "sem leitura"):
            # com o laço grande e sem chiller, a entrada pode ficar estável mesmo com vazão
            return [Alert("info", "fisica", "F11", "Temperaturas não mostram efeito claro da circulação",
                          f"Medidor: {medidor}; {evid}. Pode ser normal sem controle de temperatura do fluido.", sig)]
        if cf:
            return [Alert("aviso", "fisica", "F11", "Sem sinal de circulação na cold plate",
                          f"O nome indica CF={cf}, mas as temperaturas indicam fluido parado: {evid}.", sig)]
        return [Alert("info", "fisica", "F11", "Fluido parado na cold plate (coerente com o ensaio)", evid + ".", sig)]
    if circula:
        if medidor is None:
            return [Alert("info", "fisica", "F11", "Há sinais de circulação na cold plate", evid + ".", sig)]
        return [Alert("info", "fisica", "F11", "Circulação coerente com o medidor de vazão",
                      f"Medidor: {medidor}; {evid}.", sig)]
    return [Alert("info", "fisica", "F11", "Circulação inconclusiva", evid + ".", sig)]


@rule("F10", "Erros do Orion durante o ensaio")
def r_orion(ctx):
    need(ctx, "orion_errors")
    segs = intervals((ctx.df["orion_errors"] > 0).to_numpy(), ctx.t, 0, join_gap=30)
    return _alerts_from_segments(segs, nivel="aviso", categoria="fisica", codigo="F10",
                                 titulo="Orion indicou erro ativo", detalhe="Confira o log de erros do BMS.",
                                 sinais=["orion_errors"])


# ================================================================== BALANÇOS
@rule("B01", "Balanços de energia")
def r_balance(ctx):
    if not ctx.balances:
        raise NotApplicable("nenhum balanço configurado para este tipo de ensaio")
    b = ctx.cfg["balanco"]
    out = []
    for bal in ctx.balances.values():
        if bal.throughput_kJ / 2 < b["energia_min_kJ"]:
            out.append(Alert("info", "balanco", "B01", f"{bal.label}: troca pequena demais para avaliar",
                             f"{bal.throughput_kJ / 2:.0f} kJ trocados."))
            continue
        pct = bal.residual_pct
        nivel = "erro" if pct > b["residuo_erro_pct"] else "aviso" if pct > b["residuo_aviso_pct"] else "info"
        out.append(Alert(nivel, "balanco", "B01", f"{bal.label}: resíduo de {pct:.0f}%",
                         f"Resíduo {bal.residual_kJ:+.0f} kJ para ~{bal.throughput_kJ / 2:.0f} kJ trocados "
                         "(inclui perdas ao ambiente e energia armazenada)."))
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
    return Context(e, prof.limits(), elements, balances, thermal, dict(prof.data.get("sinais_esperados") or {}))


def run_one(ctx: Context, fn, codigo: str, nome: str, nivel: str | None = None) -> RuleRun:
    try:
        al = fn(ctx) or []
        if nivel in NIVEIS:
            for a in al:
                a.nivel = nivel
        return RuleRun(nome, True, al, codigo)
    except NotApplicable as ex:
        return RuleRun(nome, False, [], codigo, motivo=str(ex))
    except Exception as ex:  # noqa: BLE001 - uma regra com defeito não derruba o painel
        return RuleRun(nome, True, [Alert("aviso", "leitura", "X00", f"Falha na regra '{nome}'", str(ex))], codigo)


def run_user_rule(ctx: Context, r: dict, ev=None) -> RuleRun:
    from . import expr, userrules
    ev = ev or expr.Evaluator(ctx.e, ctx.elements, ctx.cfg_thermal)
    run = run_one(ctx, lambda c: userrules.run_rule(r, c, ev), str(r.get("id", "U")), str(r.get("nome", "")))
    run.origem = "usuario"
    return run


def run(e: Ensaio, smooth_s: float = 30.0, perfil=None) -> Report:
    """Roda as regras do perfil (objeto Profile, nome, ou None = automático)."""
    from . import expr, profiles
    prof = perfil if isinstance(perfil, profiles.Profile) else profiles.select(e.name, e.family, perfil)
    ctx = make_context(e, prof, smooth_s)
    runs = []
    for codigo, nome, fn in _RULES:
        st = prof.builtin_setting(codigo)
        if st.get("ativa", True) is False:
            continue
        runs.append(run_one(ctx, fn, codigo, nome, st.get("nivel")))
    ev = expr.Evaluator(e, ctx.elements, ctx.cfg_thermal)
    for r in prof.regras:
        if not isinstance(r, dict) or r.get("ativa", True) is False:
            continue
        runs.append(run_user_rule(ctx, r, ev))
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
