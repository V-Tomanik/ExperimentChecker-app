"""Perfis, regras sem programação e expressões."""
import numpy as np
import yaml
from pathlib import Path
import pytest

from painel_ensaios import checks, expr, model, profiles, rules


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
    assert {r.codigo for r in rep.runs} >= {"Q01", "F01", "F11", "L04"}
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
    e = _load(tmp_tests, "p102")      # aquecedor sem resposta
    p = profiles.default().copy("Usuário")
    p.data["regras"] = [
        {"id": "U10", "nome": "faixa", "tipo": "faixa", "nivel": "erro", "valor": "duty_pct", "max": 60},
        {"id": "U11", "nome": "causa", "tipo": "causa_efeito", "nivel": "aviso", "causa": "duty_pct > 40",
         "causa_duracao_s": 60, "efeito": "T_heater_out", "sentido": "sobe", "minimo": 0.5, "dentro_de_s": 300},
        {"id": "U12", "nome": "cond", "tipo": "condicao", "nivel": "aviso", "quando": "duty_pct > 40",
         "exigir": "T_heater_out - T_return > 0.5", "duracao_s": 120},
        {"id": "U14", "nome": "falta", "tipo": "faixa", "nivel": "erro", "valor": "pressao_x", "max": 3},
    ]
    assert profiles.validate(p.data) == []
    rep = checks.run(e, perfil=p)
    c = codes(rep)
    assert {"U10", "U11", "U12"} <= c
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


def test_profile_save_and_import(tmp_tests, tmp_path):
    p = profiles.default().copy("Réplica")
    f = profiles.save(p)
    assert f.parent == profiles.user_dir()
    assert profiles.get_or_default("Réplica").nome == "Réplica"
    assert profiles.get_or_default(None).nome == "Padrão"
    assert checks.run(_load(tmp_tests, "p101"), perfil="Réplica").perfil == "Réplica"
    out = profiles.export(p, tmp_path / "exportado.yaml")
    f.unlink()
    assert profiles.get("Réplica") is None
    assert profiles.import_file(out).nome == "Réplica"
    assert profiles.get("Réplica") is not None
    bad = tmp_path / "ruim.yaml"
    bad.write_text("nome: X\nregras:\n  - {id: U1, tipo: faixa}\n", encoding="utf-8")
    with pytest.raises(ValueError):
        profiles.import_file(bad)


def test_old_copy_with_errors_does_not_hide_default(tmp_tests):
    """Cópia do Padrão salva pela v0.3 (com tipos removidos) não pode esconder o Padrão."""
    import shutil
    from pathlib import Path
    d = profiles.user_dir(create=True)
    shutil.copy(Path(__file__).parent / "old_padrao_v03.yaml", d / "Padrão.yaml")
    ok = [p.nome for p in profiles.list_profiles() if not p.erros]
    ruins = [p.nome for p in profiles.list_profiles() if p.erros]
    assert "Padrão" in ok and ruins == ["Padrão (cópia com erros)"]


def test_graficos_accept_original_names(tmp_tests):
    from painel_ensaios import panels
    import painel_ensaios.config as config
    (config.user_dir(create=True) / "graficos.yaml").write_text(
        "paineis:\n  - {chave: b, titulo: B, sinais: [BT1, T_cell_02, 'BT2*', nada]}\n", encoding="utf-8")
    config.reload()
    rep = checks.run(_load(tmp_tests, "a101"))
    p = panels.build(rep)
    assert len(p) == 1 and [t.name for t in p[0].traces][:2] == ["Célula 1", "Célula 2"]
    assert p[0].ausentes == ["nada"]


def test_pattern_functions(tmp_tests):
    e = _load(tmp_tests, "a101")
    ev = expr.Evaluator(e)
    med = ev.eval_num('mediana_de("T_cell_*")')
    assert np.nanmax(np.abs(med - e.df[[c for c in e.df if c.startswith("T_cell_")]].median(axis=1))) < 1e-9
    assert ev.eval_num('quantil_de(0.9, "T_cell_*") - quantil_de(0.1, "T_cell_*")').min() >= 0
    with pytest.raises(expr.ExprError):
        expr.parse('media("T_cell_*")')


def test_python_style_logic(tmp_tests):
    e = _load(tmp_tests, "a101")
    ev = expr.Evaluator(e, params={"lim": 0.3})
    ref = ev.eval_num("not (flow_lpm >= lim and duty_pct > 5)")
    for alt in ("!(flow_lpm >= lim && duty_pct > 5)", "não (flow_lpm >= lim e duty_pct > 5)",
                "flow_lpm < lim or duty_pct <= 5", "flow_lpm < lim || !(duty_pct > 5)"):
        assert np.array_equal(np.asarray(ev.eval_num(alt), bool), np.asarray(ref, bool)), alt
    assert expr._prep("a != b") == "a != b"
    assert np.all(ev.eval_num("True and not False"))


def test_uso_dos_nomes():
    data = yaml.safe_load(open(Path(profiles.__file__).parent / "config" / "perfis" / "padrao.yaml", encoding="utf-8"))
    uso = profiles.uso(data)
    nao_usados = [n for n, onde in uso.items() if not onde]
    assert nao_usados == [], nao_usados
    assert "F11b" in uso["fluido_parado"] and "indicio_circulacao" in uso["fluido_parado"]
    assert "F11" in uso["variacao_entrada"]          # usado na mensagem
    assert profiles.validate(data) == []
