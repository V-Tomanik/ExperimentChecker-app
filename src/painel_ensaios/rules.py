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
CATEGORIAS = ("qualidade", "fisica", "balanco", "leitura", "usuario")

# Campo: (chave, rótulo, tipo do campo, obrigatório, ajuda curta, ajuda longa)
# tipos de campo: texto, expr (série ou número), escalar (expressão que dá um número),
# num (número ou expressão), lista, escolha (tupla), bool
COMUNS = [
    ("id", "Código", "texto", True, "curto e único, ex. F01",
     "Identifica a regra nos alertas, no Excel e nos relatórios. Use letras e números (ex. Q06a, U01)."),
    ("nome", "Título do alerta", "texto", True, "texto do alerta; aceita {sinal}, {rotulo} e {expressão}",
     "Aparece como título de cada alerta. {rotulo} = nome legível do sinal atual (regras 'para cada'), "
     "{sinal} = nome curto; {expressão:.1f} mostra um valor calculado, ex. {media(duty_pct):.0f}."),
    ("nivel", "Nível", NIVEIS, True, "erro, aviso ou info",
     "erro: o dado provavelmente está errado. aviso: vale olhar. info: só uma observação."),
    ("categoria", "Categoria", CATEGORIAS, False, "agrupa os alertas",
     "qualidade (aquisição e sensores), fisica (coerência física), balanco (energia), leitura (arquivos), "
     "usuario (outras)."),
    ("mensagem", "Explicação", "texto", False, "detalhe do alerta; aceita {expressão}",
     "Texto mostrado abaixo do título: o que conferir. Pode incluir valores calculados no trecho do alerta, "
     "ex. 'ΔT medido {media(T_heater_out - T_return):.2f} K'."),
    ("tipos_ensaio", "Só para tipos de ensaio", "lista", False, "vazio = todos",
     "Lista de tipos (definidos em Configuração › Leitura), ex. labview, legacy, logger, hil. "
     "A regra é ignorada nos outros."),
    ("se", "Só se (condição do ensaio)", "escalar", False, "ex. com_bateria e n_celulas >= 5",
     "Condição avaliada uma vez para o ensaio inteiro. Se for falsa, a regra fica 'não avaliada'. "
     "Use para pular ensaios sem bateria, sem células etc."),
    ("para_cada", "Para cada sinal", "lista", False, "ex. T_*  (vazio = uma vez só)",
     "Repete a regra para cada sinal cujo nome casa com um dos padrões (* = qualquer texto). "
     "Dentro das expressões, x é o sinal da vez."),
    ("exceto", "Exceto sinais", "lista", False, "ex. T_amb, T_cell_*",
     "Padrões de sinais que ficam de fora do 'para cada'."),
]

TIPOS = {
    "faixa": {
        "titulo": "Faixa de valores",
        "curto": "faixa",
        "descricao": "Um sinal ou expressão deve ficar entre um mínimo e um máximo. Gera alerta nos trechos fora "
                     "da faixa (ex. temperatura acima de 95 °C, vazão negativa, saltos rápidos demais).",
        "campos": [
            ("valor", "Sinal ou expressão", "expr", True, "ex. T_heater_out  ou  abs(derivada(x))",
             "O que é comparado com a faixa, a cada amostra."),
            ("min", "Mínimo", "num", False, "vazio = sem limite inferior",
             "Número, parâmetro do perfil ou expressão que dê um número."),
            ("max", "Máximo", "num", False, "vazio = sem limite superior",
             "Número, parâmetro do perfil ou expressão que dê um número."),
            ("quando", "Só quando", "expr", False, "ex. flow_lpm > vazao_min_lpm",
             "Só verifica nas amostras em que esta condição vale."),
            ("duracao_s", "Fora por pelo menos (s)", "num", False, "0 = basta uma amostra",
             "Ignora saídas da faixa mais curtas que isto."),
            ("juntar_s", "Juntar trechos a menos de (s)", "num", False, "0 = não junta",
             "Trechos separados por menos que isto viram um só."),
            ("um_alerta", "Um alerta só", "bool", False, "resume todos os trechos num alerta",
             "Marcado: um único alerta com a lista de trechos. Desmarcado: um alerta por trecho (até 5)."),
        ],
    },
    "condicao": {
        "titulo": "Condição que deve valer",
        "curto": "condição",
        "descricao": "Quando a primeira condição vale, a segunda também deve valer. Gera alerta nos trechos em que "
                     "não vale por pelo menos N segundos (ex. bomba ligada → deve haver vazão).",
        "campos": [
            ("quando", "Quando", "expr", False, "vazio = sempre; ex. pump_hz > 1",
             "Situação em que a exigência se aplica."),
            ("exigir", "Exigir", "expr", True, "ex. flow_lpm >= vazao_min_lpm",
             "O que deve ser verdade nessa situação."),
            ("duracao_s", "Por pelo menos (s)", "num", False, "ignora violações mais curtas",
             "Duração mínima de uma violação para virar alerta."),
            ("juntar_s", "Juntar trechos a menos de (s)", "num", False, "0 = não junta",
             "Trechos separados por menos que isto viram um só."),
            ("um_alerta", "Um alerta só", "bool", False, "resume todos os trechos num alerta",
             "Marcado: um único alerta com a lista de trechos."),
        ],
    },
    "trechos": {
        "titulo": "Verificação por trecho",
        "curto": "por trecho",
        "descricao": "Acha os trechos em que uma condição vale (ex. aquecedor ligado por 2 min) e, em cada um, "
                     "confere um resultado numérico calculado só naquele trecho (ex. ΔT medido ≥ 30% do esperado).",
        "campos": [
            ("quando", "Trechos onde", "expr", True, "ex. duty_pct >= duty_min_pct",
             "Define os trechos que serão analisados."),
            ("duracao_s", "Trecho com pelo menos (s)", "num", False, "trechos mais curtos são ignorados",
             "Duração mínima de um trecho."),
            ("parte", "Parte do trecho", ("inteiro", "segunda_metade", "primeira_metade"), False,
             "segunda metade = já em regime",
             "Em que parte de cada trecho as funções de resumo (media, mediana…) são calculadas."),
            ("se_trecho", "Só se no trecho", "escalar", False, "ex. media(P_aquecedor_esperada) > 50",
             "Condição (um número) calculada no trecho; se falsa, o trecho é pulado."),
            ("exigir", "Exigir no trecho", "escalar", True, "ex. media(Q_heater) > 0.6 * media(P_aquecedor_esperada)",
             "Condição (um número) calculada no trecho. Se falsa, gera alerta para o trecho."),
            ("um_alerta", "Um alerta só", "bool", False, "junta os trechos que falharam",
             "Marcado: um único alerta ('em N de M trechos'), com valores calculados sobre todos eles."),
        ],
    },
    "ensaio": {
        "titulo": "Condição do ensaio inteiro",
        "curto": "ensaio inteiro",
        "descricao": "Uma condição calculada uma vez (ex. o medidor de vazão nunca saiu do zero; o resíduo do "
                     "balanço é menor que 15%). Opcionalmente só nas amostras de um trecho (ex. em repouso).",
        "campos": [
            ("quando", "Só nas amostras onde", "expr", False, "vazio = ensaio inteiro",
             "Restringe as funções de resumo a estas amostras."),
            ("duracao_s", "Em trechos de pelo menos (s)", "num", False, "com 'Só nas amostras onde'",
             "Só conta trechos contínuos desta duração."),
            ("exigir", "Exigir", "escalar", True, "ex. não (desvio(flow_lpm) < 0.05 e mediana(flow_lpm) <= 0.3)",
             "Condição que deve ser verdadeira; se falsa, gera um alerta."),
        ],
    },
    "causa_efeito": {
        "titulo": "Causa → efeito",
        "curto": "causa → efeito",
        "descricao": "Se a causa vale por pelo menos N s, o efeito deve mudar no sentido esperado pelo menos X "
                     "dentro de T s (ex. válvula do chiller aberta → retorno esfria 0,2 K em 5 min).",
        "campos": [
            ("causa", "Causa", "expr", True, "ex. duty_pct > 50",
             "Condição que dispara a verificação."),
            ("causa_duracao_s", "Causa por pelo menos (s)", "num", False, "padrão 60",
             "Só trechos de causa com esta duração."),
            ("efeito", "Efeito (sinal ou expressão)", "expr", True, "ex. T_heater_out",
             "Sinal que deve reagir."),
            ("sentido", "Sentido", ("sobe", "desce", "muda"), True, "como o efeito deve mudar",
             "sobe/desce em relação ao valor logo antes da causa; muda = qualquer sentido."),
            ("minimo", "Mudança mínima", "num", True, "na unidade do efeito (ex. K)",
             "Quanto o efeito tem de mudar."),
            ("dentro_de_s", "Dentro de (s)", "num", False, "padrão 300",
             "Tempo máximo, contado do início da causa."),
        ],
    },
    "nome_ensaio": {
        "titulo": "Comparação com o nome do ensaio",
        "curto": "nome do ensaio",
        "descricao": "Compara uma estatística do sinal com o valor escrito no nome do ensaio (ex. TA30 → 30 °C; "
                     "CF5 → 5 L/min).",
        "campos": [
            ("parametro", "Parâmetro do nome", "texto", True, "ex. TA, TF, CF, CT, C, D",
             "Os parâmetros reconhecidos no nome estão em Configuração › Leitura."),
            ("valor", "Sinal ou expressão", "expr", True, "ex. T_amb",
             "Sinal comparado com o valor do nome."),
            ("estatistica", "Estatística", ("mediana", "media", "maximo", "minimo", "final"), True, "",
             "Como resumir o sinal num número."),
            ("quando", "Só quando", "expr", False, "ex. flow_lpm > vazao_min_lpm",
             "Só usa as amostras em que isto vale."),
            ("tolerancia", "Tolerância", "num", True, "diferença máxima aceita",
             "Na unidade do sinal."),
        ],
    },
    "sinais_obrigatorios": {
        "titulo": "Sinais obrigatórios",
        "curto": "sinais obrigatórios",
        "descricao": "Os sinais listados devem existir no ensaio (com pelo menos um valor válido). "
                     "Útil para pegar colunas que não foram reconhecidas ou canais desligados.",
        "campos": [
            ("sinais", "Sinais", "lista", False, "ex. duty_pct, flow_lpm",
             "Sinais exigidos em todos os ensaios em que a regra roda."),
            ("por_tipo", "Por tipo de ensaio", "mapa", False, "tipo: lista de sinais",
             "Sinais exigidos conforme o tipo do ensaio. No formulário: uma linha por tipo, "
             "ex. 'labview: duty_pct, flow_lpm'."),
        ],
    },
    "notas_leitura": {
        "titulo": "Notas da leitura",
        "curto": "notas da leitura",
        "descricao": "Transforma em alertas o que aconteceu ao ler os arquivos: avisos do leitor, alinhamento "
                     "incerto entre arquivos e erros gravados pelo BMS Orion.",
        "campos": [
            ("fonte", "O quê", ("notas", "alinhamento", "erros_orion"), True, "",
             "notas = mensagens do leitor; alinhamento = sincronização duvidosa; "
             "erros_orion = arquivos de erro do BMS."),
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
        return [f"tipo desconhecido: {tipo!r} (use {', '.join(TIPOS)})"]
    for key, lab, kind, req, *_ in fields(tipo):
        v = rule.get(key)
        empty = v is None or (isinstance(v, str) and not v.strip()) or v == [] or v == {}
        if req and empty:
            errs.append(f"'{lab}' é obrigatório")
            continue
        if empty:
            continue
        if kind in ("expr", "escalar") or (kind == "num" and not isinstance(v, (int, float))):
            try:
                expr.parse(v)
            except expr.ExprError as ex:
                errs.append(f"{lab}: {ex}")
        elif isinstance(kind, tuple) and v not in kind:
            errs.append(f"{lab}: use um de {', '.join(kind)}")
        elif kind == "mapa" and not isinstance(v, dict):
            errs.append(f"{lab}: deve ser tipo: [sinais]")
    return errs


def new_rule(tipo: str, rid: str) -> dict:
    base = {"id": rid, "nome": TIPOS[tipo]["titulo"], "tipo": tipo, "ativa": True, "nivel": "aviso",
            "categoria": "usuario"}
    if tipo == "causa_efeito":
        base.update(sentido="sobe", causa_duracao_s=60, dentro_de_s=300)
    if tipo == "nome_ensaio":
        base.update(estatistica="mediana")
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

    tipos = rule.get("tipos_ensaio") or []
    if isinstance(tipos, str):
        tipos = [tipos]
    if tipos and ctx.e.family not in tipos:
        raise NotApplicable(f"só para {', '.join(tipos)}")
    try:
        has_se = rule.get("se") not in (None, "")
        if rule.get("para_cada"):
            sigs = _signals_for(rule, ctx.e)
            if not sigs:
                raise NotApplicable("nenhum sinal casa com 'para cada'")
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
                raise NotApplicable("não se aplica a nenhum dos sinais")
            return out
        if has_se and not ev.eval_scalar(rule["se"]):
            raise NotApplicable(f"condição 'se' falsa: {rule['se']}")
        return _run_one(rule, ctx, ev, None)
    except expr.MissingSignal as ex:
        raise NotApplicable(f"falta {ex.args[0]}") from None


def _alert(rule, ev, sig, t_ini=None, t_fim=None, extra_det="", mask=None):
    from .checks import Alert
    info = schema.signal_info(sig) if sig else None
    names = {"sinal": sig or "", "rotulo": info.label if info else ""}
    wev = ev.with_mask(mask) if mask is not None else ev
    titulo = expr.render(rule.get("nome") or rule.get("id", "Regra"), wev, names)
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
        extra = f"{n} amostra(s); trechos: {summarize_intervals(segs)}."
        return [_alert(rule, ev, sig, segs[0][0], segs[-1][1], extra, m)]
    out = []
    for a, b in segs[:5]:
        m = (t >= a) & (t <= b)
        out.append(_alert(rule, ev, sig, a, b, f"({(b - a) / 60:.1f} min)", m))
    if len(segs) > 5:
        out.append(_alert(rule, ev, sig, segs[5][0], segs[-1][1], f"(+{len(segs) - 5} trechos semelhantes)"))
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
            rule = dict(rule, mensagem=f"Valores de {np.nanmin(vals):.4g} a {np.nanmax(vals):.4g}, "
                                       f"faixa [{'−∞' if lo is None else f'{lo:g}'}, "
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
            raise NotApplicable(f"nenhum trecho com {rule['quando']}")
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
            raise NotApplicable("nenhum trecho passou em 'só se no trecho'")
        if out and rule.get("um_alerta"):
            m = np.zeros(len(t), bool)
            for a_ in out:
                m |= (t >= a_.t_ini) & (t <= a_.t_fim)
            return [_alert(rule, ev, sig, out[0].t_ini, out[-1].t_fim,
                           f"Em {len(out)} de {n_av} trechos.", m)]
        if len(out) > 5:
            first = out[:5]
            last = out[5]
            last.detalhe = (last.detalhe + f" (+{len(out) - 6} trechos semelhantes)").strip()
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
                raise NotApplicable(f"nenhum trecho com {rule['quando']}")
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
                verbo = {"sobe": "subiu", "desce": "desceu", "muda": "mudou"}[sentido]
                det = (f"{rule['causa']} durante {(b - a) / 60:.1f} min, mas {rule['efeito']} {verbo} só "
                       f"{ch:.3g} (mínimo {need:g}) em {min(b - a, within):.0f} s.")
                out.append(_alert(rule, ev, sig, a, min(b, a + within), det, w))
        if len(out) > 5:
            out[5].detalhe += f" (+{len(out) - 6} trechos semelhantes)"
            out[5].t_fim = out[-1].t_fim
            out = out[:6]
        return out

    if tipo == "nome_ensaio":
        par = str(rule["parametro"])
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
        tol = _num(ev, rule, "tolerancia", 0.0)
        if abs(s - ref) > tol:
            return [_alert(rule, ev, sig, extra_det=f"{est} de {rule['valor']} = {s:.3g}; o nome diz {par} = "
                                                    f"{ref:g} (tolerância {tol:g}).")]
        return []

    if tipo == "sinais_obrigatorios":
        req = list(rule.get("sinais") or [])
        req += list((rule.get("por_tipo") or {}).get(ctx.e.family, []) or [])
        if not req:
            raise NotApplicable(f"nada exigido para o tipo {ctx.e.family}")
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
            out = []
            for name, s in ctx.e.syncs.items():
                if s.method == "correlacao" and not s.reliable:
                    out.append(Alert(titulo=f"Alinhamento incerto com {name}",
                                     detalhe=f"Atraso escolhido {s.offset_s:.0f} s, mas o pico de correlação é pouco "
                                             f"destacado (razão {s.peak_ratio:.2f}); confira antes de usar esses sinais.",
                                     **base))
            return out
        if fonte == "erros_orion":
            return [Alert(titulo="Erro registrado pelo Orion", detalhe=m, **base) for m in ctx.e.orion_errors]
    raise ValueError(f"tipo desconhecido: {tipo}")


def _sigs(rule, current=None) -> list[str]:
    out = [current] if current else []
    for key in ("valor", "quando", "exigir", "causa", "efeito"):
        if rule.get(key):
            try:
                out += [n for n in expr.names(rule[key]) if n not in out and n != "x"]
            except expr.ExprError:
                pass
    return out
