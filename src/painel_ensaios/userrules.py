"""Regras criadas pelo usuário, sem programação (declaradas no perfil YAML).

Tipos:

* ``faixa``         – um sinal/expressão deve ficar entre mínimo e máximo;
* ``condicao``      – "quando A, exigir B" por pelo menos N segundos;
* ``causa_efeito``  – se A vale por N s, B deve subir/descer pelo menos X em T s;
* ``nome_ensaio``   – uma estatística do sinal deve bater com o valor no nome
  do ensaio (TA, TF, CF, …) dentro de uma tolerância.

``TIPOS`` descreve os campos de cada tipo; o app usa essa descrição para
montar o formulário de edição.
"""
from __future__ import annotations

import numpy as np

from . import expr

NIVEIS = ("erro", "aviso", "info")
CATEGORIAS = ("usuario", "qualidade", "fisica", "balanco")

# campo: (chave, rótulo, tipo do campo, obrigatório, ajuda)
COMUNS = [
    ("id", "Código", "texto", True, "curto e único, ex. U01"),
    ("nome", "Nome", "texto", True, "aparece no alerta"),
    ("nivel", "Nível", ("erro", "aviso", "info"), True, "erro = dado provavelmente errado"),
    ("mensagem", "Explicação", "texto", False, "texto extra mostrado no alerta (o que conferir)"),
    ("tipos_ensaio", "Só para tipos de ensaio", "lista", False,
     "vazio = todos; ex. labview, legacy, logger, hil"),
]

TIPOS = {
    "faixa": {
        "titulo": "Faixa de valores",
        "descricao": "O sinal (ou expressão) deve ficar entre o mínimo e o máximo.",
        "campos": [
            ("valor", "Sinal ou expressão", "expr", True, "ex. T_heater_out  ou  T_cp_out - T_cp_in"),
            ("min", "Mínimo", "num", False, "vazio = sem limite inferior"),
            ("max", "Máximo", "num", False, "vazio = sem limite superior"),
            ("quando", "Só quando (opcional)", "expr", False, "ex. flow_lpm > 0.3"),
            ("duracao_s", "Fora da faixa por pelo menos (s)", "num", False, "0 = basta uma amostra"),
        ],
    },
    "condicao": {
        "titulo": "Condição que deve valer",
        "descricao": "Quando a primeira condição vale, a segunda também deve valer. "
                     "Gera alerta nos trechos em que não vale por pelo menos N segundos.",
        "campos": [
            ("quando", "Quando (opcional)", "expr", False, "ex. duty_pct > 10 e flow_lpm > 0.3 (vazio = sempre)"),
            ("exigir", "Exigir", "expr", True, "ex. T_heater_out > T_return"),
            ("duracao_s", "Por pelo menos (s)", "num", False, "ignora violações mais curtas"),
        ],
    },
    "causa_efeito": {
        "titulo": "Causa → efeito",
        "descricao": "Se a causa vale por pelo menos N s, o efeito deve mudar no sentido "
                     "esperado pelo menos X dentro de T s.",
        "campos": [
            ("causa", "Causa", "expr", True, "ex. duty_pct > 50"),
            ("causa_duracao_s", "Causa por pelo menos (s)", "num", False, "padrão 60"),
            ("efeito", "Efeito (sinal ou expressão)", "expr", True, "ex. T_heater_out"),
            ("sentido", "Sentido", ("sobe", "desce", "muda"), True, ""),
            ("minimo", "Mudança mínima", "num", True, "na unidade do efeito (ex. K)"),
            ("dentro_de_s", "Dentro de (s)", "num", False, "padrão 300"),
        ],
    },
    "nome_ensaio": {
        "titulo": "Comparação com o nome do ensaio",
        "descricao": "Compara uma estatística do sinal com o valor escrito no nome do ensaio "
                     "(ex. TA30 → 30 °C).",
        "campos": [
            ("parametro", "Parâmetro do nome", ("TA", "TF", "CF", "CT", "C", "D", "VF"), True, ""),
            ("valor", "Sinal ou expressão", "expr", True, "ex. T_amb"),
            ("estatistica", "Estatística", ("mediana", "media", "maximo", "minimo", "final"), True, ""),
            ("quando", "Só quando (opcional)", "expr", False, "ex. flow_lpm > 0.3"),
            ("tolerancia", "Tolerância", "num", True, "diferença máxima aceita"),
        ],
    },
}


def fields(tipo: str) -> list:
    return COMUNS + TIPOS[tipo]["campos"]


def validate(rule: dict) -> list[str]:
    """Erros de preenchimento (lista vazia = ok)."""
    errs = []
    tipo = rule.get("tipo")
    if tipo not in TIPOS:
        return [f"tipo desconhecido: {tipo!r} (use {', '.join(TIPOS)})"]
    for key, lab, kind, req, _ in fields(tipo):
        v = rule.get(key)
        empty = v is None or (isinstance(v, str) and not v.strip()) or v == []
        if req and empty:
            errs.append(f"'{lab}' é obrigatório")
            continue
        if empty:
            continue
        if kind == "expr":
            try:
                expr.parse(str(v))
            except expr.ExprError as ex:
                errs.append(f"{lab}: {ex}")
        elif kind == "num":
            try:
                float(v)
            except (TypeError, ValueError):
                errs.append(f"{lab}: precisa ser um número")
        elif isinstance(kind, tuple) and v not in kind:
            errs.append(f"{lab}: use um de {', '.join(kind)}")
    return errs


def _num(rule, key, default=None):
    v = rule.get(key)
    if v is None or (isinstance(v, str) and not v.strip()):
        return default
    return float(v)


def run_rule(rule: dict, ctx, ev: expr.Evaluator):
    """Executa uma regra declarativa. Levanta checks.NotApplicable se faltar sinal."""
    from .checks import Alert, NotApplicable, intervals, summarize_intervals, _alerts_from_segments

    tipos = rule.get("tipos_ensaio") or []
    if tipos and ctx.e.family not in tipos:
        raise NotApplicable(f"só para {', '.join(tipos)}")
    t = ev.t
    nivel = rule.get("nivel", "aviso")
    base = dict(nivel=nivel, categoria=rule.get("categoria", "usuario"), codigo=str(rule.get("id", "U")),
                titulo=str(rule.get("nome", rule.get("id", "Regra"))))
    msg = str(rule.get("mensagem") or "").strip()
    try:
        tipo = rule["tipo"]
        if tipo == "faixa":
            v = ev.eval_num(rule["valor"])
            lo, hi = _num(rule, "min"), _num(rule, "max")
            bad = np.zeros(len(t), bool)
            if lo is not None:
                bad |= v < lo
            if hi is not None:
                bad |= v > hi
            if rule.get("quando"):
                bad &= ev.eval_bool(rule["quando"])
            segs = intervals(bad, t, _num(rule, "duracao_s", 0.0))
            if not segs:
                return []
            vals = v[bad]
            det = (f"{rule['valor']} fora de [{'−∞' if lo is None else lo}, {'+∞' if hi is None else hi}] "
                   f"(de {np.nanmin(vals):.3g} a {np.nanmax(vals):.3g}) em {summarize_intervals(segs)}.")
            return _alerts_from_segments(segs, detalhe=(msg + " " + det).strip(), sinais=_sigs(rule), **base)

        if tipo == "condicao":
            when = ev.eval_bool(rule["quando"]) if rule.get("quando") else np.ones(len(t), bool)
            req = ev.eval_bool(rule["exigir"])
            bad = when & ~req
            segs = intervals(bad, t, _num(rule, "duracao_s", 0.0))
            if not segs:
                return []
            det = (f"{'Quando ' + rule['quando'] + ', ' if rule.get('quando') else ''}"
                   f"não vale: {rule['exigir']} ({summarize_intervals(segs)}).")
            return _alerts_from_segments(segs, detalhe=(msg + " " + det).strip(), sinais=_sigs(rule), **base)

        if tipo == "causa_efeito":
            cause = ev.eval_bool(rule["causa"])
            eff = ev.eval_num(rule["efeito"])
            dur = _num(rule, "causa_duracao_s", 60.0)
            within = _num(rule, "dentro_de_s", 300.0)
            need = _num(rule, "minimo", 0.0)
            sentido = rule.get("sentido", "sobe")
            out = []
            for a, b in intervals(cause, t, dur):
                w = (t >= a) & (t <= min(b, a + within))
                y = eff[w]
                y = y[np.isfinite(y)]
                if len(y) < 2:
                    continue
                # referência: o último valor antes de a causa começar
                prev = eff[(t < a) & np.isfinite(eff)]
                y0 = prev[-1] if len(prev) else y[0]
                ch = {"sobe": np.max(y) - y0, "desce": y0 - np.min(y),
                      "muda": max(np.max(y) - y0, y0 - np.min(y))}[sentido]
                if ch < need:
                    det = (f"{rule['causa']} durante {(b - a) / 60:.1f} min, mas {rule['efeito']} "
                           f"{ {'sobe': 'subiu', 'desce': 'desceu', 'muda': 'mudou'}[sentido] } só {ch:.3g} "
                           f"(mínimo {need:g}) em {min(b - a, within):.0f} s.")
                    out.append(Alert(t_ini=a, t_fim=min(b, a + within), detalhe=(msg + " " + det).strip(),
                                     sinais=_sigs(rule), **base))
            if len(out) > 5:
                extra = out[5]
                extra.detalhe += f" (+{len(out) - 6} trechos semelhantes)"
                extra.t_fim = out[-1].t_fim
                out = out[:6]
            return out

        if tipo == "nome_ensaio":
            par = rule["parametro"]
            try:
                ref = float(ctx.e.meta.get(par))
            except (TypeError, ValueError):
                raise NotApplicable(f"{par} não está no nome do ensaio") from None
            v = ev.eval_num(rule["valor"])
            if rule.get("quando"):
                v = np.where(ev.eval_bool(rule["quando"]), v, np.nan)
            v = v[np.isfinite(v)]
            if not len(v):
                raise NotApplicable("sem amostras válidas")
            est = rule.get("estatistica", "mediana")
            s = {"mediana": np.median, "media": np.mean, "maximo": np.max, "minimo": np.min,
                 "final": lambda x: x[-1]}[est](v)
            tol = _num(rule, "tolerancia", 0.0)
            if abs(s - ref) > tol:
                det = f"{est} de {rule['valor']} = {s:.3g}, mas o nome diz {par} = {ref:g} (tolerância {tol:g})."
                return [Alert(detalhe=(msg + " " + det).strip(), sinais=_sigs(rule), **base)]
            return []
    except expr.MissingSignal as ex:
        raise NotApplicable(f"falta {ex.args[0]}") from None
    raise ValueError(f"tipo desconhecido: {rule.get('tipo')}")


def _sigs(rule) -> list[str]:
    out = []
    for key in ("valor", "quando", "exigir", "causa", "efeito"):
        if rule.get(key):
            try:
                out += [n for n in expr.names(rule[key]) if n not in out]
            except expr.ExprError:
                pass
    return out


def new_rule(tipo: str, rid: str) -> dict:
    base = {"id": rid, "nome": TIPOS[tipo]["titulo"], "tipo": tipo, "ativa": True, "nivel": "aviso"}
    if tipo == "causa_efeito":
        base.update(sentido="sobe", causa_duracao_s=60, dentro_de_s=300)
    if tipo == "nome_ensaio":
        base.update(estatistica="mediana")
    return base
