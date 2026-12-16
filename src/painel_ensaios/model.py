"""Descoberta e carregamento de ensaios.

Um ensaio é uma pasta cujo nome começa com aNNN/pNNN (DETEBAT, Pump Tests) ou,
fora dessas pastas, cada arquivo de dados principal (ex. HIL_v2).
A descoberta usa só os nomes dos arquivos: nada é baixado do OneDrive até o
ensaio ser aberto.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from . import config, schema, sync
from .io import readers


def _cfg() -> dict:
    return config.load("leitura")


def _test_dir():
    return re.compile(_cfg().get("pasta_ensaio", r"^[ap]\d{2,3}(\b|_|$)"), re.I)


def _skip_dirs():
    return re.compile(_cfg().get("pastas_ignoradas", r"^\."), re.I)


def _exts() -> set[str]:
    return {x.lower() for x in _cfg().get("extensoes", [".csv", ".mat", ".txt"])}


# ------------------------------------------------------------------ meta
def parse_name(name: str) -> dict:
    """Extrai as especificações do nome da pasta (ex. a020_C0.3_D0.3_TA30_TF_CF)."""
    cfg = _cfg().get("nome_ensaio") or {}
    meta: dict = {}
    series = {str(k).lower(): v for k, v in (cfg.get("series") or {}).items()}
    m = re.match(r"^([A-Za-z])(\d+)", name)
    if m and m.group(1).lower() in series:
        meta["serie"] = series[m.group(1).lower()]
        meta["numero"] = int(m.group(2))
    keys = sorted((cfg.get("parametros") or {}), key=len, reverse=True)
    if keys:
        tok_re = re.compile(r"(" + "|".join(map(re.escape, keys)) + r")([\d.\-]*)", re.I)
        for tok in re.split(r"[_\s]+", name):
            mm = tok_re.fullmatch(tok)
            if not mm:
                continue
            key, val = mm.group(1).upper(), mm.group(2)
            meta[key] = val if val else None
    bp = cfg.get("bateria_parametro", "B")
    if bp in meta:
        meta["com_bateria"] = meta[bp] == "1"
    elif meta.get("serie") in (cfg.get("bateria_por_serie") or {}):
        meta["com_bateria"] = bool(cfg["bateria_por_serie"][meta["serie"]])
    return meta


def descr() -> dict:
    return dict((_cfg().get("nome_ensaio") or {}).get("parametros") or {})


# ------------------------------------------------------------------ descoberta
@dataclass
class TestRef:
    name: str
    folder: Path
    files: list[Path]

    @property
    def key(self) -> str:
        return str(self.folder / self.name)


def _data_files(folder: Path) -> list[Path]:
    try:
        ext = _exts()
        return sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in ext)
    except OSError:
        return []


_PAPEL = {"principal": "primary", "logger": "logger", "orion": "orion", "orion_erro": "orion_error",
          "fonte": "source", "ignorar": "skip"}


def _role_by_name(p: Path) -> str:
    n = p.name.lower()
    for r in _cfg().get("papeis") or []:
        if re.search(r["nome"], n, re.I) and not (r.get("exceto") and re.search(r["exceto"], n, re.I)):
            return _PAPEL.get(r.get("papel", "principal"), "primary")
    return "primary"


def discover(root: Path, max_depth: int | None = None) -> list[TestRef]:
    root = Path(root)
    tests: list[TestRef] = []
    TEST_DIR, SKIP_DIRS = _test_dir(), _skip_dirs()
    max_depth = int(_cfg().get("profundidade_max", 6)) if max_depth is None else max_depth

    def walk(folder: Path, depth: int):
        if depth > max_depth:
            return
        if TEST_DIR.match(folder.name):
            files = _data_files(folder)
            if not files:   # ex. p036 com os dados numa subpasta
                for sub in sorted(folder.iterdir()):
                    if sub.is_dir() and not SKIP_DIRS.search(sub.name):
                        files += _data_files(sub)
            if files:
                tests.append(TestRef(folder.name, folder, files))
            return
        files = _data_files(folder)
        prim = [f for f in files if _role_by_name(f) == "primary"]
        for f in prim:
            tests.append(TestRef(f.stem.replace(".csv", ""), folder, [f]))
        try:
            subs = sorted(p for p in folder.iterdir() if p.is_dir() and not SKIP_DIRS.search(p.name))
        except OSError:
            subs = []
        for s in subs:
            walk(s, depth + 1)

    walk(root, 0)
    return tests


# ------------------------------------------------------------------ ensaio
@dataclass
class Ensaio:
    ref: TestRef
    family: str = "?"
    meta: dict = field(default_factory=dict)
    df: pd.DataFrame = field(default_factory=pd.DataFrame)   # sinais canônicos, coluna t_s
    t0: datetime | None = None
    t0_estimated: bool = False
    mapping: dict = field(default_factory=dict)
    unmapped: list = field(default_factory=list)
    sentinels: dict = field(default_factory=dict)
    sources: dict = field(default_factory=dict)              # papel -> arquivo usado
    notes: list = field(default_factory=list)                # mensagens de leitura
    orion_errors: list = field(default_factory=list)
    syncs: dict = field(default_factory=dict)
    load_seconds: float = 0.0
    columns: list = field(default_factory=list)              # tratamento de cada coluna original (por fonte)
    with_orion: bool = True

    @property
    def name(self) -> str:
        return self.ref.name

    @property
    def duration_s(self) -> float:
        return float(self.df["t_s"].iloc[-1] - self.df["t_s"].iloc[0]) if len(self.df) else 0.0

    @property
    def dt_s(self) -> float:
        return float(np.nanmedian(np.diff(self.df["t_s"]))) if len(self.df) > 2 else float("nan")

    def has(self, *cols) -> bool:
        return all(c in self.df and self.df[c].notna().any() for c in cols)

    def abs_time(self) -> pd.Series | None:
        if self.t0 is None:
            return None
        return pd.Timestamp(self.t0) + pd.to_timedelta(self.df["t_s"], unit="s")


def _classify(files: list[Path]) -> dict[str, list[tuple[Path, str]]]:
    """Agrupa os arquivos pelo papel, confirmando o formato pelo conteúdo."""
    groups: dict[str, list[tuple[Path, str]]] = {}
    for f in files:
        role = _role_by_name(f)
        if role == "skip":
            continue
        kind = readers.sniff(f) if f.suffix.lower() != ".mat" else "mat"
        if kind in ("labview_raw", "profile", "unknown", "unreadable"):
            continue
        if kind == "orion_error":
            role = "orion_error"
        elif kind == "orion" or (kind == "mat" and role == "orion"):
            role = "orion"
        elif kind == "source" or (kind == "mat" and role == "source"):
            role = "source"
        elif kind == "logger" or (kind == "mat" and role == "logger"):
            role = "logger"
        else:
            role = "primary"
        groups.setdefault(role, []).append((f, kind))
    return groups


def _pick(cands: list[tuple[Path, str]], order: list[str]) -> tuple[Path, str] | None:
    for k in order:
        sel = [c for c in cands if c[1] == k]
        if sel:
            return max(sel, key=lambda c: c[0].stat().st_size)
    return None


def load(ref: TestRef, with_orion: bool = True, progress=None) -> Ensaio:
    t_start = time.time()
    e = Ensaio(ref=ref, meta=parse_name(ref.name), with_orion=with_orion)
    say = progress or (lambda msg: None)
    groups = _classify(ref.files)

    # --- fonte principal: LabVIEW > legado > logger > .mat
    prim = _pick(groups.get("primary", []), ["labview", "legacy", "mat"])
    logger = _pick(groups.get("logger", []), ["logger", "mat"])
    legacy_aux = None
    if prim is not None and prim[1] == "legacy" and logger is not None:
        # arquivo antigo sem temperaturas identificadas: o logger vira principal e o
        # LabVIEW antigo entra como auxiliar (duty, válvula), alinhado pela vazão
        legacy_aux, prim, logger = prim, logger, None
    if prim is None and logger is not None:
        prim, logger = logger, None
    if prim is None:
        raise ValueError("nenhum arquivo de dados principal reconhecido")
    path, kind = prim
    say(f"Lendo {path.name}")
    raw = readers.read_mat(path) if kind == "mat" else readers.READERS[kind](path)
    e.notes += raw.notes
    e.t0 = raw.t0
    c = schema.canonicalize(raw.df, ref.name)
    e.df, e.mapping, e.unmapped, e.sentinels = c.df, c.mapping, c.unmapped, c.sentinels
    e.columns += [dict(fonte=path.name, **r) for r in c.columns]
    e.sources["principal"] = path
    if e.t0 is None and raw.kind in ("labview", "legacy"):
        # o LabVIEW não grava a data: estima o início pela hora de modificação do
        # arquivo (fim da gravação) menos a duração
        e.t0 = mtime_start(path, float(e.df["t_s"].iloc[-1]))
        if e.t0 is not None:
            e.t0_estimated = True
            e.notes.append(f"Início estimado pela data de modificação do arquivo ({e.t0:%Y-%m-%d %H:%M})")
    e.family = classify(e, raw)
    if kind == "mat" and e.family == "labview" and raw.kind == "mat":
        e.notes.append("Dados lidos do .mat (sem CSV equivalente)")
    if e.family == "logger":
        e.notes.append("Só há o logger Keysight: sem registro de duty nem da válvula")

    if legacy_aux is not None:
        try:
            lraw = readers.read_legacy(legacy_aux[0])
            lc = schema.canonicalize(lraw.df, ref.name)
            e.columns += [dict(fonte=legacy_aux[0].name, **r) for r in lc.columns]
            lt0 = mtime_start(legacy_aux[0], float(lc.df["t_s"].iloc[-1]))
            _merge_aux(e, lc.df, lt0, "labview antigo", **_aux("labview_antigo"), aux_estimated=True)
            e.sources["labview antigo"] = legacy_aux[0]
            e.family = "labview"
            e.notes = [n for n in e.notes if not n.startswith("Só há o logger")]
        except Exception as ex:  # noqa: BLE001
            e.notes.append(f"Falha ao ler {legacy_aux[0].name}: {ex}")

    # --- erros do Orion
    for f, _ in groups.get("orion_error", []):
        try:
            e.orion_errors += [f"{f.name}: {m}" for m in readers.read_orion_error(f)]
        except OSError:
            pass

    # --- Orion: corrente, SOC, tensão do pack
    orion = _pick(groups.get("orion", []), ["mat", "orion"]) if with_orion else None
    if orion is not None:
        try:
            say(f"Lendo {orion[0].name}")
            oraw = readers.read_mat(orion[0]) if orion[1] == "mat" else readers.read_orion(orion[0])
            oc = schema.canonicalize(oraw.df, ref.name)
            e.columns += [dict(fonte=orion[0].name, **r) for r in oc.columns]
            _merge_aux(e, oc.df, oraw.t0, "orion", **_aux("orion"))
            e.sources["orion"] = orion[0]
        except Exception as ex:  # noqa: BLE001 - mostra o problema sem derrubar o ensaio
            e.notes.append(f"Falha ao ler o Orion ({orion[0].name}): {ex}")

    # --- Fonte Cinergia
    src = _pick(groups.get("source", []), ["source"])
    if src is not None:
        try:
            sraw = readers.read_source(src[0])
            sdf = sraw.df
            t0_src = None
            if e.t0 is not None:
                day = datetime(e.t0.year, e.t0.month, e.t0.day)
                t0_src = day + timedelta(seconds=float(sdf["tod_s"].iloc[0]))
                if t0_src < e.t0 - timedelta(hours=12):
                    t0_src += timedelta(days=1)
            sc = schema.canonicalize(sdf.drop(columns=["tod_s", "source_mode"], errors="ignore"), ref.name)
            e.columns += [dict(fonte=src[0].name, **r) for r in sc.columns]
            _merge_aux(e, sc.df, t0_src, "fonte", **_aux("fonte"))
            e.sources["fonte"] = src[0]
        except Exception as ex:  # noqa: BLE001
            e.notes.append(f"Falha ao ler a fonte ({src[0].name}): {ex}")

    alt = _cfg().get("corrente_bateria_de")
    if alt and "I_bat" not in e.df and alt in e.df:
        e.df["I_bat"] = e.df[alt]
        e.notes.append(f"Corrente da bateria tomada de {alt}")
    e.load_seconds = time.time() - t_start
    return e


def classify(e: Ensaio, raw) -> str:
    """Tipo do ensaio conforme leitura.yaml (primeira regra que casar)."""
    cols = set(e.df.columns)
    kind = "legacy" if (raw.kind == "legacy" or "resSensor" in raw.df) else raw.kind
    for r in _cfg().get("tipos_ensaio") or []:
        sig = r.get("tem_algum_sinal")
        if sig and not (set(sig) & cols):
            continue
        fmt = r.get("formato")
        if fmt and kind not in fmt:
            continue
        return str(r["tipo"])
    return "labview"


def _aux(name: str) -> dict:
    a = (_cfg().get("auxiliares") or {}).get(name) or {}
    return dict(cols=list(a.get("sinais") or []), ref_sig=a.get("referencia", "V_mod"),
                aux_sig=a.get("auxiliar", "V_pack_orion"))


def mtime_start(path: Path, duration_s: float) -> datetime | None:
    """Início estimado = hora de modificação do arquivo (fim da gravação) − duração."""
    try:
        from zoneinfo import ZoneInfo
        tz = _cfg().get("fuso_horario", readers.LOCAL_TZ)
        end = datetime.fromtimestamp(path.stat().st_mtime, ZoneInfo(tz)).replace(tzinfo=None)
        return end - timedelta(seconds=duration_s)
    except Exception:  # noqa: BLE001
        return None


def _merge_aux(e: Ensaio, aux: pd.DataFrame, aux_t0, label: str, cols: list[str], ref_sig: str, aux_sig: str,
               aux_estimated: bool = False):
    if e.t0 is not None and aux_t0 is not None:
        res = sync.SyncResult((aux_t0 - e.t0).total_seconds(), float("nan"), "relogio")
        if (e.t0_estimated or aux_estimated) and e.has(ref_sig) and aux_sig in aux and aux[aux_sig].notna().any():
            # relógio aproximado: refina pela tensão numa janela de ±10 min
            sc = _cfg().get("sincronizacao") or {}
            ref = sync.xcorr_offset(e.df["t_s"], e.df[ref_sig], aux["t_s"], aux[aux_sig],
                                    center_s=res.offset_s, max_shift_s=float(sc.get("janela_s", 600)))
            if ref.method == "correlacao" and ref.peak_ratio >= float(sc.get("razao_pico_min", 1.5)):
                res = sync.SyncResult(ref.offset_s, ref.corr, "relogio+correlacao", ref.peak_ratio)
    elif e.has(ref_sig) and aux_sig in aux and aux[aux_sig].notna().any():
        res = sync.xcorr_offset(e.df["t_s"], e.df[ref_sig], aux["t_s"], aux[aux_sig])
    else:
        res = sync.SyncResult(0.0, float("nan"), "nenhum")
    e.syncs[label] = res
    if res.method == "relogio" and (e.t0_estimated or aux_estimated):
        e.notes.append(f"{label.capitalize()}: alinhado pela data de modificação dos arquivos (aproximado, "
                       "confira nos gráficos)")
    if res.method == "nenhum":
        e.notes.append(f"{label.capitalize()}: não foi possível alinhar no tempo; sinais não incorporados")
        return
    if not res.reliable:
        e.notes.append(f"{label.capitalize()}: alinhamento incerto (pico de correlação pouco destacado, "
                       f"razão {res.peak_ratio:.2f})")
    if (e.t0 is None or e.t0_estimated) and aux_t0 is not None and not aux_estimated and res.method != "relogio":
        e.t0 = aux_t0 - timedelta(seconds=res.offset_s)
    t_aux = aux["t_s"].to_numpy() + res.offset_s
    t = e.df["t_s"].to_numpy()
    for col in cols:
        if col not in aux:
            continue
        existing = e.df[col] if col in e.df else None
        if existing is not None and existing.notna().any() and (existing.abs() > 1e-6).mean() > 0.01:
            continue    # o arquivo principal já tem esse sinal válido
        v = aux[col].to_numpy(dtype=float)
        ok = np.isfinite(v)
        if ok.sum() < 2:
            continue
        y = np.interp(t, t_aux[ok], v[ok], left=np.nan, right=np.nan)
        e.df[col] = y
        e.mapping[col] = f"{label}"
