"""Gera arquivos sintéticos nos formatos reais (LabVIEW, Keysight, Orion, fonte,
legado) para testar a leitura e as regras sem depender dos dados do laboratório."""
from __future__ import annotations

from datetime import datetime, timedelta

import numpy as np
import pytest

LV_COLS = ["TickTime(ms)"] + [f"BT{i}" for i in range(1, 31)] + [
    "T_COOL_IN", "T_COOL_OUT", "T_AMB", "CP1", "CP2", "CP3", "CP4", "CP5", "T_RETORNO", "T_ENTRADA_VAL",
    "T_SAL_ENFRIA", "T_SAL_RES", "V_MOD", "P_IN", "CAUDAL_VOLUM", "P_OUT", "DutyC_Res", "Periodo_Res",
    "Valve_Refrig", "Control_Input", "TrefrigControl", "TbatControl", "DPMap", "FreqMotor"]


def _fmt(v: float) -> str:
    return f"{v:.3f}".replace(".", ",")


def simulate(n=2000, dt=3.67, heater_ok=True, flow=10.0, seed=0, swap_cp=False, dead_cell=17):
    """Laço simples: aquecedor com degraus de duty, sem bateria acoplada."""
    rng = np.random.default_rng(seed)
    t = np.arange(n) * dt
    duty = np.where((t > 1500) & (t < 3500), 50.0, 0.0)
    duty = np.where((t > 4500) & (t < 6000), 100.0, duty)
    C = flow / 60000 * 1065 * 3330          # W/K
    T_in = 20 + np.cumsum(duty / 100 * 1000 / 60000) * dt * 0.05   # retorno aquece devagar
    dT = duty / 100 * 1000 / C if heater_ok else np.zeros(n)
    T_out = T_in + dT
    noise = lambda: rng.normal(0, 0.01, n)  # noqa: E731
    cols = {c: np.full(n, 25.0) + noise() for c in LV_COLS}
    cols["TickTime(ms)"] = 1_000_000 + t * 1000
    cols[f"BT{dead_cell}"] = np.full(n, 9.9e37)
    cols["T_RETORNO"] = T_in + noise()
    cols["T_SAL_RES"] = T_out + noise()
    cols["T_ENTRADA_VAL"] = T_out - 0.02 + noise()
    a, b = (26.5, 26.0) if swap_cp else (26.0, 26.5)
    if swap_cp:   # bateria mais quente que o fluido
        for i in range(1, 31):
            if i != dead_cell:
                cols[f"BT{i}"] = 30.0 + noise()
    cols["T_COOL_IN"], cols["T_COOL_OUT"] = np.full(n, a) + noise(), np.full(n, b) + noise()
    cols["CAUDAL_VOLUM"] = flow + rng.normal(0, 0.05, n)
    cols["DutyC_Res"] = duty
    cols["Valve_Refrig"] = np.zeros(n)
    cols["FreqMotor"] = np.full(n, 30.0)
    cols["V_MOD"] = 57 + noise()
    cols["T_SAL_ENFRIA"] = 8 + noise()
    return cols


def write_labview(path, cols, garbage_line=True):
    lines = [";".join(LV_COLS) + ";"]
    if garbage_line:
        lines.append("0,000;0,000;0,000;1,0;29,000;20,000")
    n = len(cols["TickTime(ms)"])
    for i in range(n):
        lines.append(";".join(_fmt(cols[c][i]) for c in LV_COLS))
    path.write_text("\n".join(lines) + "\n", encoding="latin-1")
    return path


def write_logger(path, n=300, utf16=True, t0=datetime(2024, 4, 29, 7, 56, 2)):
    chans = [(101 + i, f"PT{i + 1}") for i in range(5)] + [(211, "T_COOL_IN"), (212, "V_MOD"), (214, "T_COOL_OUT"),
                                                         (302, "CAUDAL_VOLUMETRICO")]
    head = ["Name:,Data 8199", "Owner:,Arbin", "Acquisition Date:,4/29/2024 7:56:02 AM",
            "Channel,Name,Function", "Scan  Control:,Start Action:,Immediately"]
    hdr = "Scan,Time," + ",".join(f"{c} <{nm}> (C),Alarm {c}" for c, nm in chans)
    rows = []
    for k in range(n):
        ts = t0 + timedelta(seconds=3.41 * k)
        stamp = f"{ts.month}/{ts.day}/{ts.year} {ts:%H:%M:%S}:{ts.microsecond // 1000:03d}"
        vals = [25 + 0.01 * k] * 5 + [20.0, 50.0 - 0.01 * k, 20.5, 10.0]
        rows.append(f"{k + 1},{stamp}," + ",".join(f"{v},0" for v in vals))
    txt = "\r\n".join(head + [hdr] + rows) + "\r\n"
    path.write_bytes(txt.encode("utf-16-le") if utf16 else txt.encode())
    return path


def write_orion(path, n=500, t0=datetime(2024, 4, 29, 8, 0, 0), current=None):
    hdr = "Time,Time Since Power-On,Errors Present,Pack Amperage (Current),Pack Voltage,Pack State of Charge (SOC)"
    lines = [hdr]
    for k in range(n):
        ts = t0 + timedelta(seconds=k)
        i = current[k] if current is not None else (20.0 if 100 < k < 400 else 0.0)
        lines.append(f"{ts:%a %b %d %H:%M:%S} CEST {ts.year},{k},0,{i},{60 - 0.01 * k},{90 - 0.01 * k}")
    path.write_text("\n".join(lines) + "\n")
    return path


def write_source(path, n=100, start_s=8 * 3600 + 33 * 60 + 42.769):
    lines = ["U set;U actual;I set (PS);I actual;P set (PS);P actual;Device mode;Error;Time;"]
    for k in range(n):
        s = start_s + 0.5 * k
        hh, mm, ss = int(s // 3600), int(s % 3600 // 60), s % 60
        stamp = f"{hh:02d}:{mm:02d}:{ss:06.3f}".replace(".", ",")
        volt = f"{49 + 0.01 * k:.2f}".replace(".", ",")
        lines.append(f"67,20V;{volt}V;0021,2A;21,1A;30000W;1043W;CC;NONE;{stamp};")
    path.write_text("\n".join(lines) + "\n")
    return path


def write_legacy(path, n=500):
    rows = [f"{k:.3f}\t0.000\t10.000\t-0.2\t{10 + 0.1 * np.sin(k / 50):.3f}\t24.0\t24.0\t24.3\t10.9" for k in range(n)]
    path.write_text("\n".join(rows) + "\n")
    return path


@pytest.fixture
def tmp_tests(tmp_path):
    root = tmp_path / "Pump Tests"
    ok = root / "p101_B0_TA_CT_CF10"
    bad = root / "p102_B0_TA_CT_CF10"
    swap = tmp_path / "DETEBAT Tests" / "a101_C1_D1_TA30_TF_CF10"
    for d in (ok, bad, swap):
        d.mkdir(parents=True)
    write_labview(ok / "labview.csv", simulate(heater_ok=True))
    write_labview(bad / "labview.csv", simulate(heater_ok=False, seed=1))
    write_labview(swap / "labview.csv", simulate(swap_cp=True, seed=2))
    return tmp_path


@pytest.fixture(autouse=True)
def isolated_config(tmp_path):
    """Cada teste usa uma pasta de configuração vazia (não lê ~/.painel_ensaios)."""
    from painel_ensaios import config
    d = tmp_path / "cfg_usuario"
    old_default = config.DEFAULT_USER_DIR
    config.DEFAULT_USER_DIR = d
    config.set_user_dir(d)
    yield d
    config.DEFAULT_USER_DIR = old_default
    config.set_user_dir(None)
