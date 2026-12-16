from datetime import datetime

import numpy as np

from painel_ensaios import model, schema, sync
from painel_ensaios.io import readers

from conftest import simulate, write_labview, write_legacy, write_logger, write_orion, write_source


def test_sniff_formats(tmp_path):
    assert readers.sniff(write_labview(tmp_path / "a.csv", simulate(n=50))) == "labview"
    assert readers.sniff(write_logger(tmp_path / "b.csv")) == "logger"
    assert readers.sniff(write_logger(tmp_path / "b8.csv", utf16=False)) == "logger"
    assert readers.sniff(write_orion(tmp_path / "c.csv")) == "orion"
    assert readers.sniff(write_source(tmp_path / "d.csv")) == "source"
    assert readers.sniff(write_legacy(tmp_path / "e.csv")) == "legacy"


def test_labview_skips_garbage_and_sentinels(tmp_path):
    f = write_labview(tmp_path / "lv.csv", simulate(n=100))
    raw = readers.read_labview(f)
    assert len(raw.df) == 100
    assert raw.notes and "ignoradas" in raw.notes[0]
    c = schema.canonicalize(raw.df)
    assert c.sentinels == {"T_cell_17": 100}
    assert np.isnan(c.df["T_cell_17"]).all()
    assert abs(c.df["t_s"].iloc[1] - 3.67) < 1e-6
    assert c.mapping["T_heater_out"] == "T_SAL_RES"


def test_logger_utf16_absolute_time(tmp_path):
    raw = readers.read_logger(write_logger(tmp_path / "log.csv"))
    assert raw.t0 == datetime(2024, 4, 29, 7, 56, 2)
    c = schema.canonicalize(raw.df)
    for s in ("T_cell_01", "T_cp_in", "T_cp_out", "flow_lpm", "V_mod"):
        assert s in c.df


def test_orion_time_and_columns(tmp_path):
    raw = readers.read_orion(write_orion(tmp_path / "o.csv"))
    assert raw.t0 == datetime(2024, 4, 29, 8, 0, 0)
    c = schema.canonicalize(raw.df)
    assert {"I_bat", "V_pack_orion", "soc_pct"} <= set(c.df.columns)


def test_source_units_stripped(tmp_path):
    raw = readers.read_source(write_source(tmp_path / "s.csv"))
    assert raw.time_of_day_only
    assert abs(raw.df["V_source"].iloc[0] - 49.0) < 1e-9
    assert abs(raw.df["t_s"].iloc[2] - 1.0) < 1e-6


def test_aliases_are_case_and_symbol_insensitive():
    assert schema.canonical_name("caudal_volum") == "flow_lpm"
    assert schema.canonical_name("Pack Amperage (Current)") == "I_bat"
    assert schema.canonical_name("TSalidaColdP") == "T_cp_out"
    assert schema.canonical_name("PT7") == "T_cell_07"
    assert schema.canonical_name("CP3") == "T_plate_3"
    assert schema.canonical_name("xyz") is None


def test_parse_name():
    m = model.parse_name("a020_C0.3_D0.3_TA30_TF_CF")
    assert m["serie"] == "DETEBAT" and m["C"] == "0.3" and m["TA"] == "30" and m["TF"] is None
    assert m["com_bateria"] is True
    assert model.parse_name("p015_B0")["com_bateria"] is False


def test_xcorr_finds_offset():
    t = np.arange(0, 3000, 1.0)
    v = np.where((t > 500) & (t < 900), 1.0, 0.0) + np.where(t > 1800, 0.5, 0.0)
    true = 137.0
    res = sync.xcorr_offset(t, v, t - true, v)
    assert abs(res.offset_s - (-true)) <= 2 or abs(res.offset_s - true) <= 2
    assert res.reliable


def test_logger_with_orion_and_source_merge(tmp_path):
    d = tmp_path / "a200_C1_D1_TA30_TF_CF10"
    d.mkdir()
    write_logger(d / "a200_logger.csv", n=400)
    write_orion(d / "a200_orion.csv", n=600)
    write_source(d / "a200_source.csv", n=50, start_s=8 * 3600 + 5)
    ref = model.discover(tmp_path)[0]
    e = model.load(ref)
    assert e.syncs["orion"].method == "relogio"
    assert abs(e.syncs["orion"].offset_s - (4 * 60 - 2)) < 1e-6
    assert "I_bat" in e.df and np.nanmax(e.df["I_bat"]) == 20.0
    assert "V_source" in e.df


def test_discover_groups_test_folders(tmp_tests):
    names = sorted(r.name for r in model.discover(tmp_tests))
    assert names == ["a101_C1_D1_TA30_TF_CF10", "p101_B0_TA_CT_CF10", "p102_B0_TA_CT_CF10"]
