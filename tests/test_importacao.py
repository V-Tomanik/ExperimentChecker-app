"""Importação: fontes -> dataset unificado (.csv + .mat + receita)."""
import os
from datetime import datetime

import numpy as np
import pandas as pd
import pytest
from conftest import simulate, write_labview

from painel_ensaios import checks, ingest, model


@pytest.fixture
def ensaio_duas_fontes(tmp_path):
    """LabVIEW sem data + Orion com relógio, começando 200 s depois."""
    d = tmp_path / "a300"
    d.mkdir()
    n = 1500
    cols = simulate(n=n, dt=1.0)
    t = np.arange(n) * 1.0
    steps = np.where((t > 300) & (t < 600), -2.0, 0.0) + np.where((t > 900) & (t < 1000), 1.5, 0.0)
    cols["V_MOD"] = 57 + steps
    write_labview(d / "labview.csv", cols)
    t0 = datetime(2024, 4, 29, 8, 0, 0)
    lines = ["Time,Pack Amperage (Current),Pack Voltage,Status"]
    for k in range(n - 200):
        ts = t0 + pd.Timedelta(seconds=k)
        lines.append(f"{ts:%a %b %d %H:%M:%S} CEST {ts.year},{k % 7},{56.5 + steps[k + 200]},ok")
    (d / "orion.csv").write_text("\n".join(lines) + "\n")
    end = pd.Timestamp(t0 + pd.Timedelta(seconds=n - 200 + 600)).tz_localize("Europe/Madrid").timestamp()
    os.utime(d / "labview.csv", (end, end))
    return tmp_path, t0


def test_importa_e_valida(ensaio_duas_fontes):
    root, t0 = ensaio_duas_fontes
    ref = model.discover(root)[0]
    imp = ingest.planejar(ref)
    assert [f.nome for f in imp.fontes] == ["labview", "orion"]
    orion = imp.fontes[1]
    assert abs(orion.auto_s - 200) < 3
    imp.descricao = "Descarga 1C"
    imp.observacoes = "Linha 1\nLinha 2"
    imp.inicio_s, imp.fim_s = 100.0, 1400.0
    p = ingest.importar(ref, imp=imp)
    assert all(x.is_file() for x in p.values())
    assert p["csv"].name == "a300_unifiedDataset.csv"

    df = pd.read_csv(p["csv"])
    assert df["t_s"].iloc[0] == 0 and abs(df["t_s"].iloc[-1] - 1300) < 1e-6
    assert {"TickTime(ms)", "V_MOD", "Pack Voltage", "Pack Amperage (Current)", "Time"} <= set(df.columns)
    assert "Status" not in df                     # texto fica fora
    assert pd.Timestamp(df["Time"].iloc[0]) - (pd.Timestamp(t0) - pd.Timedelta(seconds=100)) < pd.Timedelta(seconds=3)
    # V do Orion alinhado com V_MOD do LabVIEW (offset de 0,5 V)
    dv = (df["V_MOD"] - df["Pack Voltage"]).dropna()
    assert abs(dv.median() - 0.5) < 0.05 and dv.std() < 0.2

    rec = ingest.ler_receita(ref)
    assert rec["descricao"] == "Descarga 1C" and "Linha 2" in rec["observacoes"]
    assert rec["colunas"]["Pack Voltage"] == {"fonte": "orion", "coluna": "Pack Voltage"}

    from scipy.io import loadmat
    m = loadmat(p["mat"])
    s = m["unifiedDataset"][0, 0]
    assert "PackAmperage_Current_" in s.dtype.names and "TickTime_ms_" in s.dtype.names

    # a pasta continua com um ensaio só (os arquivos gerados não são fontes)
    refs = model.discover(root)
    assert len(refs) == 1 and all("unified" not in f.name for f in refs[0].files)

    # validação usa o dataset unificado
    e = model.load(refs[0])
    assert e.dataset_unificado == p["csv"]
    assert e.mapping["V_mod"].startswith("labview") and "I_bat" in e.df
    assert abs(e.duration_s - 1300) < 1
    rep = checks.run(e)
    assert not [a for a in rep.alerts if a.codigo == "X00"]
    assert not any("not imported" in n for n in e.notes)


def test_receita_reaproveitada(ensaio_duas_fontes):
    root, _ = ensaio_duas_fontes
    ref = model.discover(root)[0]
    imp = ingest.planejar(ref)
    imp.fontes[1].ajuste_s = 5.0
    imp.descricao = "x"
    imp.passo_s = 2.0
    ingest.importar(ref, imp=imp)
    imp2 = ingest.planejar(ref)
    assert imp2.descricao == "x" and imp2.passo_s == 2.0 and imp2.fontes[1].ajuste_s == 5.0
    e = model.load(ref)
    assert "manual adjustment" in e.syncs["orion"].describe()


def test_nao_importado_avisa(tmp_tests):
    e = model.load(model.discover(tmp_tests)[0])
    assert e.dataset_unificado is None and any("not imported" in n for n in e.notes)


def test_nome_matlab():
    assert ingest.nome_matlab("Pack Amperage (Current)") == "PackAmperage_Current_"
    assert ingest.nome_matlab("TickTime(ms)") == "TickTime_ms_"
    assert ingest.nome_matlab("211 <T_COOL_IN> (C)").startswith("x211")


def test_escolher_principal(ensaio_duas_fontes):
    root, t0 = ensaio_duas_fontes
    ref = model.discover(root)[0]
    imp = ingest.planejar(ref)
    imp.inicio_s, imp.fim_s = 100.0, 1400.0
    ingest.importar(ref, imp=imp)
    # Orion como principal: o LabVIEW fica 200 s antes e o início vem do relógio do Orion
    imp2 = ingest.planejar(ref, principal="orion")
    assert [f.nome for f in imp2.fontes] == ["orion", "labview"]
    assert abs(imp2.fontes[1].auto_s + 200) < 3
    assert imp2.t0 == t0 and not imp2.t0_estimado
    assert imp2.inicio_s == 0 and imp2.fim_s is None          # cortes da principal antiga zerados
    assert any("main source changed" in a for a, _ in imp2.alertas)
    ingest.importar(ref, imp=imp2)
    assert ingest.principal_da_receita(ingest.ler_receita(ref)) == "orion"
    # reimportar sem escolher usa a principal da receita
    assert ingest.planejar(ref).principal.nome == "orion"
    e = model.load(ref)
    assert e.dataset_unificado
