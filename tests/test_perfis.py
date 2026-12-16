"""Perfis, regras sem programação, expressões e mapeamento de colunas."""
import numpy as np
import pytest

from painel_ensaios import checks, config, expr, mapping, model, profiles, rules


def _load(tmp_tests, name):
    ref = next(r for r in model.discover(tmp_tests) if r.name.startswith(name))
    return model.load(ref)


def codes(rep):
    return {a.codigo for a in rep.alerts}


# ------------------------------------------------------------------ expressões
def test_expression_rejects_code():
    for bad in ("__import__('os')", "x.real", "open('f')", "lambda: 1", "'texto'"):
        with pytest.raises(expr.ExprError):
            expr.parse(bad)


def test_expression_evaluates(tmp_tests):
    e = _load(tmp_tests, "p101")
    ev = expr.Evaluator(e)
    on = ev.eval_bool("duty_pct > 10 e flow_lpm > 0.3")
    assert 0.2 < on.mean() < 0.8
    dT = ev.eval_num("media_movel(T_heater_out - T_return, 60)")
    assert np.nanmax(dT) > 1.2
    assert (ev.eval_bool("não (duty_pct > 10)") == ~ev.eval_bool("duty_pct > 10")).all()
    with pytest.raises(expr.MissingSignal):
        ev.eval("sinal_que_nao_existe + 1")


# ------------------------------------------------------------------ perfis
def _rule(p, rid):
    return next(r for r in p.regras if r["id"] == rid)


def test_default_profile_runs_all_rules(tmp_tests):
    rep = checks.run(_load(tmp_tests, "p101"))
    assert rep.perfil == "Padrão"
    assert {r.codigo for r in rep.runs} >= {"Q01", "F01", "F11", "B01"}
    assert not {"U01", "U02"} & {r.codigo for r in rep.runs}   # exemplos vêm desligados


def test_no_rules_in_code():
    """Sem perfil não há verificação: nenhuma regra está no programa."""
    import inspect
    src = inspect.getsource(checks)
    assert "def check_" not in src and "BUILTIN" not in src
    p = profiles.Profile({"nome": "Vazio", "regras": []}, None, False, [])


def test_profile_disables_rule_and_changes_level(tmp_tests):
    e = _load(tmp_tests, "p102")
    p = profiles.default().copy("Teste")
    _rule(p, "F01")["nivel"] = "info"
    _rule(p, "Q02")["ativa"] = False
    rep = checks.run(e, perfil=p)
    f01 = [a for a in rep.alerts if a.codigo == "F01"]
    assert f01 and all(a.nivel == "info" for a in f01)
    assert "Q02" not in {r.codigo for r in rep.runs}


def test_profile_parameter_override(tmp_tests):
    e = _load(tmp_tests, "p102")
    p = profiles.default().copy("Limites")
    p.data["parametros"]["duty_min_pct"] = 101     # aquecedor nunca "ligado"
    assert "F01" not in codes(checks.run(e, perfil=p))
    assert "F01" in codes(checks.run(e, perfil=profiles.default()))


def test_trechos_and_para_cada(tmp_tests):
    e = _load(tmp_tests, "p102")
    p = profiles.default().copy("Tipos")
    p.data["regras"] = [
        {"id": "U20", "nome": "Aquecedor sem resposta", "tipo": "trechos", "nivel": "erro",
         "quando": "aquecedor_ligado", "duracao_s": 120, "exigir": "maior(dT_aquecedor) > 0.5", "um_alerta": True},
        {"id": "U21", "nome": "{rotulo} acima de 200", "tipo": "faixa", "nivel": "aviso",
         "para_cada": "T_*", "valor": "x", "max": 200},
        {"id": "U22", "nome": "Ensaio curto", "tipo": "ensaio", "nivel": "info", "exigir": "duracao_ensaio > 1e9"},
    ]
    assert profiles.validate(p.data) == []
    rep = checks.run(e, perfil=p)
    c = codes(rep)
    assert "U20" in c and "U22" in c and "U21" not in c
    assert len([a for a in rep.alerts if a.codigo == "U20"]) == 1
    assert "U20" not in codes(checks.run(_load(tmp_tests, "p101"), perfil=p))


def test_user_rules_all_types(tmp_tests):
    e = _load(tmp_tests, "p102")      # aquecedor sem resposta, CF10 no nome
    p = profiles.default().copy("Usuário")
    p.data["regras"] = [
        {"id": "U10", "nome": "faixa", "tipo": "faixa", "nivel": "erro", "valor": "duty_pct", "max": 60},
        {"id": "U11", "nome": "causa", "tipo": "causa_efeito", "nivel": "aviso", "causa": "duty_pct > 40",
         "causa_duracao_s": 60, "efeito": "T_heater_out", "sentido": "sobe", "minimo": 0.5, "dentro_de_s": 300},
        {"id": "U12", "nome": "cond", "tipo": "condicao", "nivel": "aviso", "quando": "duty_pct > 40",
         "exigir": "T_heater_out - T_return > 0.5", "duracao_s": 120},
        {"id": "U13", "nome": "nome", "tipo": "nome_ensaio", "nivel": "aviso", "parametro": "CF",
         "valor": "flow_lpm", "estatistica": "mediana", "tolerancia": 0.5},
        {"id": "U14", "nome": "falta", "tipo": "faixa", "nivel": "erro", "valor": "pressao_x", "max": 3},
    ]
    assert profiles.validate(p.data) == []
    rep = checks.run(e, perfil=p)
    c = codes(rep)
    assert {"U10", "U11", "U12"} <= c and "U13" not in c          # vazão bate com CF10
    u14 = next(r for r in rep.runs if r.codigo == "U14")
    assert not u14.avaliada and "pressao_x" in u14.motivo
    # o aquecedor bom responde: causa→efeito não dispara
    assert "U11" not in codes(checks.run(_load(tmp_tests, "p101"), perfil=p))


def test_validation_messages():
    errs = rules.validate({"id": "U1", "nome": "x", "tipo": "faixa", "nivel": "aviso", "valor": "a +"})
    assert errs and "sintaxe" in " ".join(errs)
    assert rules.validate({"tipo": "outro"})
    for tipo in rules.TIPOS:                      # todo campo tem ajuda (tooltip)
        assert rules.TIPOS[tipo]["descricao"]
        for f in rules.fields(tipo):
            assert rules.help_of(tipo, f[0])


def test_profile_save_import_and_auto_select(tmp_tests, tmp_path):
    p = profiles.default().copy("Réplica")
    p.data["aplica_a"] = {"ensaios": ["a1*"], "tipos": []}
    p.data["prioridade"] = 5
    f = profiles.save(p)
    assert f.parent == profiles.user_dir()
    assert profiles.select("a101_x", "labview").nome == "Réplica"
    assert profiles.select("p101", "labview").nome == "Padrão"
    out = profiles.export(p, tmp_path / "exportado.yaml")
    f.unlink()
    assert profiles.get("Réplica") is None
    assert profiles.import_file(out).nome == "Réplica"
    assert profiles.get("Réplica") is not None
    bad = tmp_path / "ruim.yaml"
    bad.write_text("nome: X\nregras:\n  - {id: U1, tipo: faixa}\n", encoding="utf-8")
    with pytest.raises(ValueError):
        profiles.import_file(bad)


# ------------------------------------------------------------------ mapeamento
def test_user_mapping_overrides_aliases(tmp_tests, tmp_path):
    doc = mapping.MapDoc(sinais={"T_minha": {"label": "Minha", "unit": "°C", "group": "laco"}})
    mapping.upsert(doc, mapping.MapRule("CAUDAL_VOLUM", "flow_lpm", escopo="p101*", escala=2.0, offset=1.0))
    mapping.upsert(doc, mapping.MapRule("T_SAL_ENFRIA", "T_minha"))
    mapping.upsert(doc, mapping.MapRule("V_MOD", ignorar=True))
    mapping.save_user(doc)
    e1, e2 = _load(tmp_tests, "p101"), _load(tmp_tests, "p102")
    assert abs(np.nanmedian(e1.df["flow_lpm"]) - 21.0) < 0.3       # 10 × 2 + 1
    assert abs(np.nanmedian(e2.df["flow_lpm"]) - 10.0) < 0.3       # escopo não se aplica
    assert "T_minha" in e1.df and "V_mod" not in e1.df
    row = next(c for c in e1.columns if c["coluna"] == "V_MOD")
    assert row["origem"].startswith("ignorada")
    from painel_ensaios import schema
    assert schema.signal_info("T_minha").label == "Minha"
    out = mapping.export(tmp_path / "map.yaml")
    mapping.save_user(mapping.MapDoc())
    assert "T_minha" not in _load(tmp_tests, "p101").df
    path, n = mapping.import_file(out)
    assert n == 3 and "T_minha" in _load(tmp_tests, "p101").df
