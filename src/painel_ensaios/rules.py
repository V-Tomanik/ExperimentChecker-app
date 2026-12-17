"""Tipos genéricos de regra. Todas as regras concretas vêm dos perfis (YAML).

O programa só sabe *como* avaliar cada tipo; *quais* sinais, limites,
mensagens e níveis usar está no arquivo do perfil. ``TIPOS`` descreve os
campos de cada tipo, com o texto de ajuda que o app mostra nos tooltips.
"""
from __future__ import annotations

import fnmatch

import numpy as np

from . import expr, schema

NIVEIS = ("erro", "aviso", "info")
CATEGORIAS = ("qualidade", "fisica", "leitura", "usuario")

# Campo: (chave, rótulo, tipo do campo, obrigatório, ajuda curta, ajuda longa)
# tipos de campo: texto, expr (série ou número), escalar (expressão que dá um número),
# num (número ou expressão), lista, escolha (tupla), bool
COMUNS = [
    ("id", "Code", "texto", True, "short and unique, e.g. F01",
     "Identifies the rule in alerts, Excel and reports. Use letters and numbers (e.g. Q06a, U01)."),
    ("nome", "Alert title", "texto", True, "alert text; accepts {sinal}, {rotulo} and {expression}",
     "Shown as the title of each alert. {rotulo} = readable name of the current signal ('for each' rules), "
     "{sinal} = short name; {expression:.1f} shows a computed value, e.g. {media(duty_pct):.0f}."),
    ("nivel", "Level", NIVEIS, True, "erro (error), aviso (warning) or info",
     "erro: the data is probably wrong. aviso: worth a look. info: just a note."),
    ("categoria", "Category", CATEGORIAS, False, "groups the alerts",
     "qualidade (acquisition and sensors), fisica (physical consistency), leitura (files), "
     "usuario (other)."),
    ("mensagem", "Explanation", "texto", False, "alert detail; accepts {expression}",
     "Text shown below the title: what to check. It can include values computed on the alert's stretch, "
     "e.g. 'measured ΔT {media(T_heater_out - T_return):.2f} K'."),
    ("se", "Only if (test condition)", "escalar", False, "e.g. com_bateria and n_celulas >= 5",
     "Condition evaluated once for the whole test. If false, the rule is 'not evaluated'. "
     "Use it to skip tests without a battery, without cells etc."),
    ("para_cada", "For each signal", "lista", False, "e.g. T_*  (empty = once only)",
     "Repeats the rule for each signal whose name matches one of the patterns (* = any text). "
     "Inside the expressions, x is the current signal."),
    ("exceto", "Except signals", "lista", False, "e.g. T_amb, T_cell_*",
     "Signal patterns left out of 'for each'."),
]

TIPOS = {
    "faixa": {
        "titulo": "Value range",
        "curto": "range",
        "descricao": "A signal or expression must stay between a minimum and a maximum. Raises an alert on the stretches "
                     "outside the range (e.g. temperature above 95 °C, negative flow, jumps that are too fast).",
        "campos": [
            ("valor", "Signal or expression", "expr", True, "e.g. T_heater_out  or  abs(derivada(x))",
             "What is compared with the range, at each sample."),
            ("min", "Minimum", "num", False, "empty = no lower limit",
             "Number, profile parameter or an expression that gives a number."),
            ("max", "Maximum", "num", False, "empty = no upper limit",
             "Number, profile parameter or an expression that gives a number."),
            ("quando", "Only when", "expr", False, "e.g. flow_lpm > vazao_min_lpm",
             "Only checks the samples where this condition holds."),
            ("duracao_s", "Out for at least (s)", "num", False, "0 = one sample is enough",
             "Ignores excursions shorter than this."),
            ("juntar_s", "Merge stretches closer than (s)", "num", False, "0 = do not merge",
             "Stretches separated by less than this become one."),
            ("um_alerta", "Single alert", "bool", False, "sums up all stretches in one alert",
             "Checked: a single alert with the list of stretches. Unchecked: one alert per stretch (up to 5)."),
        ],
    },
    "condicao": {
        "titulo": "Condition that must hold",
        "curto": "condition",
        "descricao": "When the first condition holds, the second must hold too. Raises an alert on the stretches where "
                     "it does not hold for at least N seconds (e.g. pump on → there must be flow).",
        "campos": [
            ("quando", "When", "expr", False, "empty = always; e.g. pump_hz > 1",
             "Situation in which the requirement applies."),
            ("exigir", "Require", "expr", True, "e.g. flow_lpm >= vazao_min_lpm",
             "What must be true in that situation."),
            ("duracao_s", "For at least (s)", "num", False, "ignores shorter violations",
             "Minimum duration of a violation to become an alert."),
            ("juntar_s", "Merge stretches closer than (s)", "num", False, "0 = do not merge",
             "Stretches separated by less than this become one."),
            ("um_alerta", "Single alert", "bool", False, "sums up all stretches in one alert",
             "Checked: a single alert with the list of stretches."),
        ],
    },
    "trechos": {
        "titulo": "Check per stretch",
        "curto": "per stretch",
        "descricao": "Finds the stretches where a condition holds (e.g. heater on for 2 min) and, on each one, "
                     "checks a numeric result computed on that stretch only (e.g. the heater outlet rose at least 0.5 K).",
        "campos": [
            ("quando", "Stretches where", "expr", True, "e.g. duty_pct >= duty_min_pct",
             "Defines the stretches to analyse."),
            ("duracao_s", "Stretch of at least (s)", "num", False, "shorter stretches are ignored",
             "Minimum duration of a stretch."),
            ("parte", "Part of the stretch", ("inteiro", "segunda_metade", "primeira_metade"), False,
             "second half = already steady",
             "Which part of each stretch the summary functions (media, mediana…) are computed on."),
            ("se_trecho", "Only if in the stretch", "escalar", False, "e.g. media(flow_lpm) > 1",
             "Condition (a number) computed on the stretch; if false, the stretch is skipped."),
            ("exigir", "Require in the stretch", "escalar", True, "e.g. maior(T_heater_out - T_return) > 0.5",
             "Condition (a number) computed on the stretch. If false, raises an alert for the stretch."),
            ("um_alerta", "Single alert", "bool", False, "merges the stretches that failed",
             "Checked: a single alert ('in N of M stretches'), with values computed over all of them."),
        ],
    },
    "ensaio": {
        "titulo": "Whole-test condition",
        "curto": "whole test",
        "descricao": "A condition computed once (e.g. the flow meter never left zero; the loop sensors "
                     "agree at rest). Optionally only on the samples of a stretch (e.g. at rest).",
        "campos": [
            ("quando", "Only on samples where", "expr", False, "empty = whole test",
             "Restricts the summary functions to these samples."),
            ("duracao_s", "In stretches of at least (s)", "num", False, "with 'Only on samples where'",
             "Only counts continuous stretches of this duration."),
            ("exigir", "Require", "escalar", True, "e.g. not (desvio(flow_lpm) < 0.05 and mediana(flow_lpm) <= 0.3)",
             "Condition that must be true; if false, raises an alert."),
        ],
    },
    "causa_efeito": {
        "titulo": "Cause → effect",
        "curto": "cause → effect",
        "descricao": "If the cause holds for at least N s, the effect must change in the expected direction by at least X "
                     "within T s (e.g. chiller valve open → return cools 0.2 K in 5 min).",
        "campos": [
            ("causa", "Cause", "expr", True, "e.g. duty_pct > 50",
             "Condition that triggers the check."),
            ("causa_duracao_s", "Cause for at least (s)", "num", False, "default 60",
             "Only cause stretches with this duration."),
            ("efeito", "Effect (signal or expression)", "expr", True, "ex. T_heater_out",
             "Signal that must react."),
            ("sentido", "Direction", ("sobe", "desce", "muda"), True, "how the effect must change",
             "sobe (rises) / desce (falls) relative to the value just before the cause; muda = either direction."),
            ("minimo", "Minimum change", "num", True, "in the effect's unit (e.g. K)",
             "How much the effect has to change."),
            ("dentro_de_s", "Within (s)", "num", False, "default 300",
             "Maximum time, counted from the start of the cause."),
        ],
    },
    "sinais_obrigatorios": {
        "titulo": "Required signals",
        "curto": "required signals",
        "descricao": "The listed signals must exist in the test (with at least one valid value). "
                     "Useful to catch columns that were not recognized or channels that were off.",
        "campos": [
            ("sinais", "Signals", "lista", True, "e.g. duty_pct, flow_lpm",
             "Signals required in every test the rule runs on (use 'Only if' to limit it, "
             "e.g. com_bateria)."),
        ],
    },
    "notas_leitura": {
        "titulo": "Reading notes",
        "curto": "reading notes",
        "descricao": "Turns what happened while reading the files into alerts: reader warnings, uncertain "
                     "alignment between data sources, columns without a defined signal and errors logged by the Orion BMS.",
        "campos": [
            ("fonte", "What", ("notas", "alinhamento", "colunas_sem_sinal", "erros_orion"), True, "",
             "notas = reader messages; alinhamento = data source aligned only by the clock, with "
             "doubtful correlation or not aligned; colunas_sem_sinal = columns that match no alias "
             "(shown with their original name); erros_orion = BMS error files."),
        ],
    },
}


def fields(tipo: str) -> list:
    return COMUNS + TIPOS[tipo]["campos"]


def help_of(tipo: str, key: str) -> str:
    for f in fields(tipo):
        if f[0] == key:
            return f[5]
    return ""


def validate(rule: dict, known_names: set | None = None) -> list[str]:
    errs = []
    tipo = rule.get("tipo")
    if tipo not in TIPOS:
        return [f"unknown type: {tipo!r} (use {', '.join(TIPOS)})"]
    for key, lab, kind, req, *_ in fields(tipo):
        v = rule.get(key)
        empty = v is None or (isinstance(v, str) and not v.strip()) or v == [] or v == {}
        if req and empty:
            errs.append(f"'{lab}' is required")
            continue
        if empty:
            continue
        if kind in ("expr", "escalar") or (kind == "num" and not isinstance(v, (int, float))):
            try:
                expr.parse(v)
            except expr.ExprError as ex:
                errs.append(f"{lab}: {ex}")
        elif isinstance(kind, tuple) and v not in kind:
            errs.append(f"{lab}: use one of {', '.join(kind)}")
        elif kind == "mapa" and not isinstance(v, dict):
            errs.append(f"{lab}: must be type: [signals]")
    return errs


def new_rule(tipo: str, rid: str) -> dict:
    base = {"id": rid, "nome": TIPOS[tipo]["titulo"], "tipo": tipo, "ativa": True, "nivel": "aviso",
            "categoria": "usuario"}
    if tipo == "causa_efeito":
        base.update(sentido="sobe", causa_duracao_s=60, dentro_de_s=300)
    if tipo == "trechos":
        base.update(parte="inteiro")
    if tipo == "notas_leitura":
        base.update(fonte="notas", categoria="leitura")
    return base


# ------------------------------------------------------------------ execução
def _num(ev, rule, key, default=None):
    v = rule.get(key)
    if v is None or (isinstance(v, str) and not v.strip()):
        return default
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    return ev.eval_scalar(v)


def _signals_for(rule, e) -> list[str]:
    pats = rule.get("para_cada") or []
    if isinstance(pats, str):
        pats = [pats]
    exc = rule.get("exceto") or []
    if isinstance(exc, str):
        exc = [exc]
    out = []
    for c in e.df.columns:
        if c == "t_s":
            continue
        if any(fnmatch.fnmatchcase(c, p) for p in pats) and not any(fnmatch.fnmatchcase(c, p) for p in exc):
            out.append(c)
    return out


def run_rule(rule: dict, ctx, ev: expr.Evaluator):
    """Executa uma regra. Levanta checks.NotApplicable se não se aplica."""
    from .checks import NotApplicable

    try:
        has_se = rule.get("se") not in (None, "")
        if rule.get("para_cada"):
            sigs = _signals_for(rule, ctx.e)
            if not sigs:
                raise NotApplicable("no signal matches 'for each'")
            out, avaliou = [], False
            for s in sigs:
                sev = ev.with_current(s)
                try:
                    if has_se and not sev.eval_scalar(rule["se"]):
                        continue
                    out += _run_one(rule, ctx, sev, s)
                    avaliou = True
                except NotApplicable:
                    continue
                except expr.MissingSignal:
                    continue
            if not avaliou:
                raise NotApplicable("does not apply to any of the signals")
            return out
        if has_se and not ev.eval_scalar(rule["se"]):
            raise NotApplicable(f"condition 'se' is false: {rule['se']}")
        return _run_one(rule, ctx, ev, None)
    except expr.MissingSignal as ex:
        raise NotApplicable(f"missing {ex.args[0]}") from None


def _alert(rule, ev, sig, t_ini=None, t_fim=None, extra_det="", mask=None):
    from .checks import Alert
    info = schema.signal_info(sig) if sig else None
    names = {"sinal": sig or "", "rotulo": info.label if info else ""}
    wev = ev.with_mask(mask) if mask is not None else ev
    titulo = expr.render(rule.get("nome") or rule.get("id", "Rule"), wev, names)
    det = expr.render(rule.get("mensagem") or "", wev, names)
    det = (det + (" " if det and extra_det else "") + extra_det).strip()
    return Alert(rule.get("nivel", "aviso"), rule.get("categoria", "usuario"), str(rule.get("id", "U")), titulo,
                 det, _sigs(rule, sig), t_ini, t_fim)


def _segments_to_alerts(rule, ev, sig, segs, bad_mask):
    from .checks import summarize_intervals
    t = ev.t
    if not segs:
        return []
    if rule.get("um_alerta"):
        m = np.zeros(len(t), bool)
        for a, b in segs:
            m |= (t >= a) & (t <= b)
        n = int(bad_mask.sum())
        extra = f"{n} sample(s); stretches: {summarize_intervals(segs)}."
        return [_alert(rule, ev, sig, segs[0][0], segs[-1][1], extra, m)]
    out = []
    for a, b in segs[:5]:
        m = (t >= a) & (t <= b)
        out.append(_alert(rule, ev, sig, a, b, f"({(b - a) / 60:.1f} min)", m))
    if len(segs) > 5:
        out.append(_alert(rule, ev, sig, segs[5][0], segs[-1][1], f"(+{len(segs) - 5} similar stretches)"))
    return out


def _run_one(rule, ctx, ev, sig):
    from .checks import NotApplicable, intervals

    t = ev.t
    tipo = rule["tipo"]
    if tipo == "faixa":
        v = ev.eval_num(rule["valor"])
        lo, hi = _num(ev, rule, "min"), _num(ev, rule, "max")
        bad = np.zeros(len(t), bool)
        if lo is not None:
            bad |= v < lo
        if hi is not None:
            bad |= v > hi
        if rule.get("quando"):
            bad &= ev.eval_bool(rule["quando"])
        segs = intervals(bad, t, _num(ev, rule, "duracao_s", 0.0), _num(ev, rule, "juntar_s", 0.0))
        if segs and not rule.get("mensagem"):
            vals = v[bad]
            rule = dict(rule, mensagem=f"Values from {np.nanmin(vals):.4g} to {np.nanmax(vals):.4g}, "
                                       f"range [{'−∞' if lo is None else f'{lo:g}'}, "
                                       f"{'+∞' if hi is None else f'{hi:g}'}].")
        return _segments_to_alerts(rule, ev, sig, segs, bad)

    if tipo == "condicao":
        when = ev.eval_bool(rule["quando"]) if rule.get("quando") else np.ones(len(t), bool)
        bad = when & ~ev.eval_bool(rule["exigir"])
        segs = intervals(bad, t, _num(ev, rule, "duracao_s", 0.0), _num(ev, rule, "juntar_s", 0.0))
        return _segments_to_alerts(rule, ev, sig, segs, bad)

    if tipo == "trechos":
        on = ev.eval_bool(rule["quando"])
        segs = intervals(on, t, _num(ev, rule, "duracao_s", 0.0))
        if not segs:
            raise NotApplicable(f"no stretch with {rule['quando']}")
        parte = rule.get("parte", "inteiro")
        out, n_av = [], 0
        for a, b in segs:
            if parte == "segunda_metade":
                m = (t >= a + (b - a) / 2) & (t <= b)
            elif parte == "primeira_metade":
                m = (t >= a) & (t <= a + (b - a) / 2)
            else:
                m = (t >= a) & (t <= b)
            wev = ev.with_mask(m)
            if rule.get("se_trecho") and not wev.eval_scalar(rule["se_trecho"]):
                continue
            n_av += 1
            if not wev.eval_scalar(rule["exigir"]):
                out.append(_alert(rule, ev, sig, a, b, "", m))
        if not n_av:
            raise NotApplicable("no stretch passed 'only if in the stretch'")
        if out and rule.get("um_alerta"):
            m = np.zeros(len(t), bool)
            for a_ in out:
                m |= (t >= a_.t_ini) & (t <= a_.t_fim)
            return [_alert(rule, ev, sig, out[0].t_ini, out[-1].t_fim,
                           f"In {len(out)} of {n_av} stretches.", m)]
        if len(out) > 5:
            first = out[:5]
            last = out[5]
            last.detalhe = (last.detalhe + f" (+{len(out) - 6} similar stretches)").strip()
            last.t_fim = out[-1].t_fim
            out = first + [last]
        return out

    if tipo == "ensaio":
        mask = None
        if rule.get("quando"):
            on = ev.eval_bool(rule["quando"])
            dur = _num(ev, rule, "duracao_s", 0.0)
            segs = intervals(on, t, dur)
            if not segs:
                raise NotApplicable(f"no stretch with {rule['quando']}")
            mask = np.zeros(len(t), bool)
            for a, b in segs:
                mask |= (t >= a) & (t <= b)
        wev = ev.with_mask(mask)
        ok = wev.eval_scalar(rule["exigir"])
        if ok:
            return []
        if mask is not None:
            idx = np.where(mask)[0]
            return [_alert(rule, ev, sig, t[idx[0]], t[idx[-1]], "", mask)]
        return [_alert(rule, ev, sig)]

    if tipo == "causa_efeito":
        cause = ev.eval_bool(rule["causa"])
        eff = ev.eval_num(rule["efeito"])
        dur = _num(ev, rule, "causa_duracao_s", 60.0)
        within = _num(ev, rule, "dentro_de_s", 300.0)
        need = _num(ev, rule, "minimo", 0.0)
        sentido = rule.get("sentido", "sobe")
        out = []
        for a, b in intervals(cause, t, dur):
            w = (t >= a) & (t <= min(b, a + within))
            y = eff[w]
            y = y[np.isfinite(y)]
            if len(y) < 2:
                continue
            prev = eff[(t < a) & np.isfinite(eff)]
            y0 = prev[-1] if len(prev) else y[0]
            ch = {"sobe": np.max(y) - y0, "desce": y0 - np.min(y),
                  "muda": max(np.max(y) - y0, y0 - np.min(y))}[sentido]
            if ch < need:
                verbo = {"sobe": "rose", "desce": "fell", "muda": "changed"}[sentido]
                det = (f"{rule['causa']} for {(b - a) / 60:.1f} min, but {rule['efeito']} {verbo} only "
                       f"{ch:.3g} (minimum {need:g}) in {min(b - a, within):.0f} s.")
                out.append(_alert(rule, ev, sig, a, min(b, a + within), det, w))
        if len(out) > 5:
            out[5].detalhe += f" (+{len(out) - 6} similar stretches)"
            out[5].t_fim = out[-1].t_fim
            out = out[:6]
        return out

    if tipo == "sinais_obrigatorios":
        req = rule.get("sinais") or []
        req = [req] if isinstance(req, str) else list(req)
        if not req:
            raise NotApplicable("no signal listed")
        miss = [s for s in req if not ctx.e.has(s)]
        if not miss:
            return []
        a = _alert(rule, ev, sig, extra_det=", ".join(f"{schema.signal_info(s).label} ({s})" for s in miss))
        a.sinais = miss
        return [a]

    if tipo == "notas_leitura":
        from .checks import Alert
        fonte = rule.get("fonte", "notas")
        base = dict(nivel=rule.get("nivel", "info"), categoria=rule.get("categoria", "leitura"),
                    codigo=str(rule.get("id", "L")))
        if fonte == "notas":
            return [Alert(titulo=n, **base) for n in ctx.e.notes]
        if fonte == "alinhamento":
            return [Alert(titulo=t, detalhe=d, **base) for t, d in ctx.e.sync_notes]
        if fonte == "colunas_sem_sinal":
            if not ctx.e.unmapped:
                return []
            cols = [f"{c} ({f})" for f, c in ctx.e.unmapped]
            return [Alert(titulo=f"{len(cols)} column(s) without a defined signal",
                          detalhe="Shown with their original name. To name one, add the column to the aliases "
                                  "of a signal (Settings › Signals): " + ", ".join(cols[:40])
                                  + (" …" if len(cols) > 40 else ""),
                          sinais=[c for _, c in ctx.e.unmapped], **base)]
        if fonte == "erros_orion":
            return [Alert(titulo="Error logged by Orion", detalhe=m, **base) for m in ctx.e.orion_errors]
    raise ValueError(f"unknown type: {tipo}")


def _sigs(rule, current=None) -> list[str]:
    out = [current] if current else []
    for key in ("valor", "quando", "exigir", "causa", "efeito"):
        if rule.get(key):
            try:
                out += [n for n in expr.names(rule[key]) if n not in out and n != "x"]
            except expr.ExprError:
                pass
    return out
