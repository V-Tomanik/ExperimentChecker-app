"""Leitores de cada formato de arquivo encontrado nos ensaios.

Todos devolvem um ``RawTable``: DataFrame com as colunas originais, uma coluna
``t_s`` (segundos desde o início) e, quando o arquivo traz, o instante absoluto
do início (``t0``). Os arquivos nunca são alterados.
"""
from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from .. import config

LOCAL_TZ = "Europe/Madrid"


@dataclass
class RawTable:
    kind: str                     # labview | legacy | logger | orion | source | mat
    path: Path
    df: pd.DataFrame              # colunas originais + "t_s"
    t0: datetime | None = None    # início absoluto, se conhecido
    time_of_day_only: bool = False
    notes: list[str] = field(default_factory=list)


# ---------------------------------------------------------------- utilidades
def read_text(path: Path, max_bytes: int | None = None) -> str:
    """Lê texto detectando UTF-16 (o logger Keysight às vezes grava assim)."""
    with open(path, "rb") as fh:
        raw = fh.read() if max_bytes is None else fh.read(max_bytes)
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", errors="replace")
    head = raw[:2000]
    if head.count(b"\x00") > len(head) // 4:
        enc = "utf-16-le" if head[1:2] == b"\x00" else "utf-16-be"
        if max_bytes is not None and len(raw) % 2:
            raw = raw[:-1]
        return raw.decode(enc, errors="replace")
    for enc in ("utf-8", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace")


def sniff(path: Path) -> str:
    """Identifica o formato pelo conteúdo (o nome do arquivo engana às vezes)."""
    suffix = path.suffix.lower()
    if suffix == ".mat":
        return "mat"
    if suffix not in (".csv", ".txt"):
        return "unknown"
    try:
        head = read_text(path, 8192)
    except OSError:
        return "unreadable"
    first = head.lstrip("﻿").splitlines()[:3] or [""]
    h = head[:4000]
    if "DTC Code" in h:
        return "orion_error"
    if "Pack Amperage" in h or "Time Since Power-On" in h:
        return "orion"
    if h.startswith("U set") or "U actual" in first[0]:
        return "source"
    if "Acquisition Date" in h or re.search(r"^Scan,Time", h, re.M):
        return "logger"
    if re.search(r"Tick(Time)?\(ms\)", first[0]):
        return "labview"
    toks = first[0].strip().strip(";").split(";")
    if len(toks) > 5 and all(t.strip().isdigit() and int(t) >= 100 for t in toks):
        return "labview_raw"
    cols = first[0].split("\t")
    if len(cols) >= 8 and _all_numeric(cols):
        return "legacy"
    if re.fullmatch(r"[\d.,;\s-]+", first[0] or "x") and len(toks) <= 4:
        return "profile"   # perfis de entrada (System_Inputs, Current...)
    return "unknown"


def _all_numeric(tokens) -> bool:
    try:
        [float(t.replace(",", ".")) for t in tokens if t.strip()]
        return True
    except ValueError:
        return False


def _time_from_columns(df: pd.DataFrame) -> pd.Series | None:
    tc = config.load("signals")["time_columns"]
    norm = {c.lower(): c for c in df.columns}
    for name in tc["ms"]:
        c = norm.get(name.lower())
        if c is not None:
            t = pd.to_numeric(df[c], errors="coerce").astype(float)
            return (t - t.dropna().iloc[0]) / 1000.0
    for name in tc["s"]:
        c = norm.get(name.lower())
        if c is not None and pd.api.types.is_numeric_dtype(df[c]):
            t = df[c].astype(float)
            return t - t.dropna().iloc[0]
    return None


# ---------------------------------------------------------------- LabVIEW
def read_labview(path: Path) -> RawTable:
    text = read_text(path)
    lines = text.lstrip("﻿").splitlines()
    header_idx = next(i for i, l in enumerate(lines[:20]) if re.search(r"Tick(Time)?\(ms\)", l))
    header = lines[header_idx].rstrip().rstrip(";").split(";")
    n = len(header)
    good, bad = [], 0
    for l in lines[header_idx + 1:]:
        if not l.strip():
            continue
        parts = l.rstrip().rstrip(";").split(";")
        if len(parts) == n:
            good.append(";".join(parts))
        else:
            bad += 1
    df = pd.read_csv(io.StringIO("\n".join(good)), sep=";", decimal=",", header=None,
                     names=header, dtype=float, na_values=["NaN", "nan", "Inf", "-Inf"])
    notes = []
    if bad:
        notes.append(f"{bad} line(s) with a different number of fields than the header were ignored")
    df["t_s"] = _time_from_columns(df)
    return RawTable("labview", path, df, notes=notes)


def read_legacy(path: Path) -> RawTable:
    sc = config.load("signals")
    df = pd.read_csv(path, sep="\t", header=None, dtype=float)
    names = list(sc["legacy_columns"])
    if df.shape[1] > len(names):
        names += [f"col{i}" for i in range(len(names), df.shape[1])]
    df.columns = names[: df.shape[1]]
    df["t_s"] = (df["iterations"] - df["iterations"].iloc[0]) * float(sc["legacy_dt_s"])
    return RawTable("legacy", path, df,
                    notes=["Old file without a header: columns and 0.1 s step assumed (T1–T4 to be confirmed)"])


# ---------------------------------------------------------------- Keysight
_KS_COL = re.compile(r"^\s*(\d+)\s*<([^>]+)>")


def read_logger(path: Path) -> RawTable:
    text = read_text(path)
    lines = text.lstrip("﻿").splitlines()
    hi = next(i for i, l in enumerate(lines[:200]) if l.startswith("Scan,Time"))
    header = lines[hi].split(",")
    body = "\n".join(lines[hi + 1:])
    df = pd.read_csv(io.StringIO(body), header=None, names=header, index_col=False, low_memory=False)
    keep, rename = [], {}
    for c in header:
        m = _KS_COL.match(c)
        if m:
            keep.append(c)
            rename[c] = m.group(2).strip()
    times = pd.to_datetime(df["Time"].astype(str).str.strip(), format="%m/%d/%Y %H:%M:%S:%f", errors="coerce")
    out = df[keep].rename(columns=rename).apply(pd.to_numeric, errors="coerce")
    t0 = times.dropna().iloc[0].to_pydatetime() if times.notna().any() else None
    out["t_s"] = (times - times.dropna().iloc[0]).dt.total_seconds() if t0 else np.arange(len(out), dtype=float)
    return RawTable("logger", path, out, t0=t0)


# ---------------------------------------------------------------- Orion BMS
def _parse_orion_time(s: pd.Series) -> pd.Series:
    # "Tue Oct 15 16:53:33 CEST 2024" -> remove o fuso (CET/CEST), que o pandas não entende
    cleaned = s.astype(str).str.replace(r"\s+[A-Z]{3,4}\s+(\d{4})$", r" \1", regex=True)
    return pd.to_datetime(cleaned, format="%a %b %d %H:%M:%S %Y", errors="coerce")


def read_orion(path: Path, todas_colunas: bool = False) -> RawTable:
    # o log do Orion tem centenas de colunas: na validação lê só Time e as que casam
    # com algum alias; na importação lê todas
    from .. import schema
    usecols = None if todas_colunas else (lambda c: c.strip() == "Time" or schema.canonical(c.strip()) is not None)
    df = pd.read_csv(path, usecols=usecols, low_memory=False)
    df.columns = [c.strip() for c in df.columns]
    times = _parse_orion_time(df["Time"])
    df = df.drop(columns=["Time"]).apply(pd.to_numeric, errors="coerce")
    if todas_colunas:
        df = df.loc[:, df.notna().any()]          # colunas de texto viram NaN: fora
    ok = times.notna()
    df, times = df[ok].reset_index(drop=True), times[ok].reset_index(drop=True)
    t0 = times.iloc[0].to_pydatetime() if len(times) else None
    df["t_s"] = (times - times.iloc[0]).dt.total_seconds() if len(times) else []
    return RawTable("orion", path, df, t0=t0)


def read_orion_error(path: Path) -> list[str]:
    txt = read_text(path, 4000)
    msgs = re.findall(r"<b>(.*?)</b>", txt, flags=re.I)
    return msgs or [txt.splitlines()[0][:200]]


# ---------------------------------------------------------------- Fonte Cinergia
def read_source(path: Path) -> RawTable:
    df = pd.read_csv(path, sep=";", dtype=str, index_col=False)
    df = df.loc[:, ~df.columns.str.startswith("Unnamed")]
    out = pd.DataFrame()
    for col, name in (("U actual", "V_source"), ("I actual", "I_source"), ("P actual", "P_source")):
        if col in df:
            out[name] = pd.to_numeric(df[col].str.replace(r"[^\d,.\-]", "", regex=True)
                                      .str.replace(",", "."), errors="coerce")
    if "Device mode" in df:
        out["source_mode"] = df["Device mode"]
    tod = pd.to_timedelta(df["Time"].str.replace(",", "."), errors="coerce")
    # passa da meia-noite: soma 1 dia quando o relógio volta
    days = (tod.diff() < pd.Timedelta(hours=-12)).cumsum()
    tod = tod + pd.to_timedelta(days, unit="D")
    out["t_s"] = (tod - tod.dropna().iloc[0]).dt.total_seconds()
    out["tod_s"] = tod.dt.total_seconds()
    return RawTable("source", path, out, time_of_day_only=True,
                    notes=["Cinergia source: the file only has the time of day (no date)"])


# ---------------------------------------------------------------- MATLAB
def read_mat(path: Path) -> RawTable:
    import matio  # pacote PyPI "mat-io": lê tabelas MATLAB

    data = matio.load_from_mat(str(path))
    frames = [v for k, v in data.items() if isinstance(v, pd.DataFrame)]
    if not frames:
        raise ValueError("the .mat does not contain a table")
    df = frames[0].copy()
    t0 = None
    if "Time" in df and df["Time"].dtype == object:   # Orion: Time vem como texto
        times = _parse_orion_time(df["Time"].map(lambda x: x[0] if isinstance(x, (list, np.ndarray)) else x))
        df = df.drop(columns=["Time"])
        t0 = times.dropna().iloc[0].to_pydatetime() if times.notna().any() else None
        df["t_s"] = (times - times.dropna().iloc[0]).dt.total_seconds()
    elif "Time" in df and pd.api.types.is_datetime64_any_dtype(df["Time"]):
        # o mat-io devolve datetime com fuso em UTC (sem o fuso); o resto dos
        # arquivos está na hora local de Valência
        times = df.pop("Time")
        if times.dt.tz is None:
            times = times.dt.tz_localize("UTC")
        from .. import config
        tz = config.load("leitura").get("fuso_horario", LOCAL_TZ)
        times = times.dt.tz_convert(tz).dt.tz_localize(None)
        t0 = times.dropna().iloc[0].to_pydatetime() if times.notna().any() else None
        df["t_s"] = (times - times.dropna().iloc[0]).dt.total_seconds()
    else:
        for c in list(df.columns):
            if pd.api.types.is_timedelta64_dtype(df[c]) or pd.api.types.is_datetime64_any_dtype(df[c]):
                if c in ("TimeFormated", "CalculatedTime", "timePassed"):
                    df = df.drop(columns=[c])
        t = _time_from_columns(df)
        if t is None and "iterations" in df:
            t = (df["iterations"] - df["iterations"].iloc[0]) * float(config.load("signals")["legacy_dt_s"])
        df["t_s"] = t if t is not None else np.arange(len(df), dtype=float)
    df = df[[c for c in df.columns if c == "t_s" or pd.api.types.is_numeric_dtype(df[c])]]
    kind = "orion_mat" if "PackVoltage" in df or "PackAmperage_Current_" in df else "mat"
    return RawTable(kind, path, df.reset_index(drop=True), t0=t0)


# leitores pelo nome usado em leitura.yaml (campo "leitor" das fontes de dados)
LEITORES = {
    "labview": read_labview,
    "labview_antigo": read_legacy,
    "keysight": read_logger,
    "orion": read_orion,
    "cinergia": read_source,
    "mat": read_mat,
}
# formato reconhecido pelo conteúdo (sniff) -> leitor
SNIFF_LEITOR = {"labview": "labview", "legacy": "labview_antigo", "logger": "keysight", "orion": "orion",
                "source": "cinergia", "mat": "mat", "orion_error": "orion_erros"}


def leitor_de(path: Path) -> str | None:
    """Leitor pelo conteúdo do arquivo (None = não é um arquivo de dados conhecido)."""
    return SNIFF_LEITOR.get(sniff(path))
