import numpy as np

from painel_ensaios import checks, heat, model


def _rep(tmp_tests, name):
    ref = next(r for r in model.discover(tmp_tests) if r.name.startswith(name))
    return checks.run(model.load(ref))


def codes(rep, nivel=None):
    return {a.codigo for a in rep.alerts if nivel is None or a.nivel == nivel}


def test_heater_ok_has_no_heater_errors(tmp_tests):
    rep = _rep(tmp_tests, "p101")
    assert "F01" not in codes(rep)
    f02 = [a for a in rep.alerts if a.codigo == "F02"]
    assert f02 and f02[0].nivel == "info"          # potência coerente com o duty


def test_heater_without_response_is_flagged(tmp_tests):
    rep = _rep(tmp_tests, "p102")
    f01 = [a for a in rep.alerts if a.codigo == "F01"]
    assert len(f01) == 2 and all(a.nivel == "erro" for a in f01)
    assert f01[0].t_ini is not None and f01[0].t_fim > f01[0].t_ini


def test_dead_cell_reported(tmp_tests):
    rep = _rep(tmp_tests, "p101")
    q02 = [a for a in rep.alerts if a.codigo == "Q02"]
    assert q02 and "Célula 17" in q02[0].titulo


def test_swapped_cold_plate_sensors(tmp_tests):
    rep = _rep(tmp_tests, "a101")
    assert "F09" in codes(rep)


def test_heater_energy_matches_input(tmp_tests):
    rep = _rep(tmp_tests, "p101")
    el = rep.elements["heater"]
    t = rep.ensaio.df["t_s"]
    expected = float(np.trapezoid(heat.heater_expected_W(rep.ensaio), t)) / 1000
    assert abs(el.energy_kJ(t) / expected - 1) < 0.1


def test_fluid_props_reasonable():
    rho, cp = heat.fluid_props([20.0])
    assert 1050 < rho[0] < 1090 and 3200 < cp[0] < 3500


def test_intervals_helper():
    t = np.arange(10.0)
    m = np.array([0, 1, 1, 0, 0, 1, 1, 1, 0, 1], bool)
    assert checks.intervals(m, t) == [(1, 2), (5, 7), (9, 9)]
    assert checks.intervals(m, t, min_dur=2) == [(5, 7)]
    assert checks.intervals(m, t, join_gap=3) == [(1, 9)]


def test_every_rule_runs_without_exception(tmp_tests):
    for r in model.discover(tmp_tests):
        rep = checks.run(model.load(r))
        assert not [a for a in rep.alerts if a.codigo == "X00"], [a.detalhe for a in rep.alerts if a.codigo == "X00"]


def test_report_html(tmp_tests, tmp_path):
    from painel_ensaios import report
    rep = _rep(tmp_tests, "p102")
    out = report.save_html(rep, tmp_path / "r.html")
    txt = out.read_text(encoding="utf-8")
    assert "Aquecedor ligado" in txt and "plotly" in txt.lower()


def _battery_test(tmp_path, name, flow, tin):
    """Bateria aquecendo 30 K; flow e T_COOL_IN dados como funções de t."""
    from conftest import simulate, write_labview
    cols = simulate(n=2000)
    t = (cols["TickTime(ms)"] - cols["TickTime(ms)"][0]) / 1000
    rise = 30 * t / t[-1]
    for i in range(1, 31):
        if i != 17:
            cols[f"BT{i}"] = 25 + rise
    cols["CAUDAL_VOLUM"] = flow(t)
    cols["T_COOL_IN"] = tin(t, rise)
    cols["T_COOL_OUT"] = cols["T_COOL_IN"] + 0.5
    cols["DutyC_Res"] = 0 * t
    d = tmp_path / name
    d.mkdir()
    write_labview(d / "labview.csv", cols)
    return checks.run(model.load(model.TestRef(name, d, [d / "labview.csv"])))


def test_dead_flow_meter_with_circulation(tmp_path):
    rep = _battery_test(tmp_path, "a301_C1_D1_TA30_TF_CF10", lambda t: -5.0 + 0 * t,
                        lambda t, rise: 25 + 0.8 * rise)        # fluido acompanha a bateria
    assert "Q10" in codes(rep)
    f11 = [a for a in rep.alerts if a.codigo == "F11"]
    assert f11[0].nivel == "erro"


def test_stagnant_fluid_named_with_flow(tmp_path):
    rep = _battery_test(tmp_path, "a302_C1_D1_TA30_TF_CF10", lambda t: -5.0 + 0 * t,
                        lambda t, rise: 25 + 0.02 * rise)       # entrada parada
    f11 = [a for a in rep.alerts if a.codigo == "F11"]
    assert f11[0].nivel == "aviso" and "CF=10" in f11[0].detalhe


def test_stagnant_fluid_without_flow_in_name(tmp_path):
    rep = _battery_test(tmp_path, "a303_C1_D1_TA30_TF_CF", lambda t: -5.0 + 0 * t,
                        lambda t, rise: 25 + 0.02 * rise)
    f11 = [a for a in rep.alerts if a.codigo == "F11"]
    assert f11[0].nivel == "info"
