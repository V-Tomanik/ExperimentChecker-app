"""Descoberta e carregamento de ensaios.

Tudo o que é configurável está em leitura.yaml (fontes de dados, sincronização)
e signals.yaml (aliases):

1. ``discover``: com ``por_pasta=True`` cada pasta que tem arquivos de dados é um
   ensaio; com ``False`` cada arquivo de dados é um ensaio. Só usa os nomes dos
   arquivos: nada é baixado do OneDrive até o ensaio ser aberto.
2. ``load``: liga cada arquivo a uma fonte de dados (pelo nome), lê cada fonte
   como uma tabela no tempo, converte as colunas em sinais, sincroniza as
   fontes com a principal e une tudo num dataset único.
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


UNIFICADO = "_unifieddataset"      # arquivos gerados pela importação (não são fontes)


def _cfg() -> dict:
    return config.load("leitura")


def _skip_dirs():
    return re.compile(_cfg().get("pastas_ignoradas") or r"^\.", re.I)


def _exts() -> list[str]:
    return [x.lower() for x in _cfg().get("extensoes", [".csv", ".mat"])]


@dataclass
class Fonte:
    nome: str
    arquivo: str
    leitor: str | None = None
    principal: bool = False
    sincronizar: list | None = None
    preferir: list | None = None
    janela_s: float | None = None


def fontes() -> list[Fonte]:
    out = []
    for nome, spec in (_cfg().get("fontes_de_dados") or {}).items():
        spec = spec or {}
        sinc = spec.get("sincronizar")
        out.append(Fonte(str(nome), str(spec.get("arquivo", ".")), spec.get("leitor"), bool(spec.get("principal")),
                         [sinc] if isinstance(sinc, str) else sinc, spec.get("preferir"), spec.get("janela_s")))
    return out


def fonte_de(path: Path, lista: list[Fonte] | None = None) -> Fonte | None:
    """Primeira fonte de dados cujo padrão casa com o nome do arquivo."""
    for f in lista if lista is not None else fontes():
        if re.search(f.arquivo, path.name, re.I):
            return f
    return None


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
        ext = set(_exts())
        return sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in ext
                      and UNIFICADO not in p.name.lower())
    except OSError:
        return []


def _stem(p: Path) -> str:
    s = p.name
    while Path(s).suffix.lower() in set(_exts()) | {".csv"}:
        s = s[: -len(Path(s).suffix)]
    return s


def _ext_rank(p: Path, pref: list | None) -> int:
    pref = [x.lower() for x in (pref or _cfg().get("preferir") or [".csv", ".mat"])]
    return pref.index(p.suffix.lower()) if p.suffix.lower() in pref else len(pref)


def _drop_duplicates(files: list[Path]) -> list[Path]:
    """Mesmo nome com extensões diferentes (ex. x.csv e x.mat): fica a extensão preferida."""
    best: dict[str, Path] = {}
    for f in files:
        k = _stem(f).lower()
        if k not in best or _ext_rank(f, None) < _ext_rank(best[k], None):
            best[k] = f
    return sorted(best.values())


def discover(root: Path, por_pasta: bool = True, max_depth: int = 8) -> list[TestRef]:
    root = Path(root)
    tests: list[TestRef] = []
    skip = _skip_dirs()
    lista = fontes()

    def walk(folder: Path, depth: int):
        if depth > max_depth:
            return
        files = _data_files(folder)
        if files:
            if por_pasta:
                tests.append(TestRef(folder.name, folder, files))
            else:
                for f in _drop_duplicates(files):
                    fo = fonte_de(f, lista)
                    if fo is not None and fo.leitor in ("ignorar", "orion_erros"):
                        continue
                    tests.append(TestRef(_stem(f), folder, [f]))
        try:
            subs = sorted(p for p in folder.iterdir() if p.is_dir() and not skip.search(p.name))
        except OSError:
            subs = []
        for s in subs:
            walk(s, depth + 1)

    walk(root, 0)
    # nomes repetidos (ex. duas pastas "Data"): acrescenta a pasta de cima
    seen: dict[str, int] = {}
    for t in tests:
        seen[t.name] = seen.get(t.name, 0) + 1
    for t in tests:
        if seen[t.name] > 1:
            t.name = f"{t.folder.parent.name}/{t.name}"
    return tests


# ------------------------------------------------------------------ ensaio
@dataclass
class Ensaio:
    ref: TestRef
    df: pd.DataFrame = field(default_factory=pd.DataFrame)   # dataset único: t_s + sinais
    t0: datetime | None = None
    t0_estimated: bool = False
    mapping: dict = field(default_factory=dict)              # sinal -> "fonte: coluna"
    unmapped: list = field(default_factory=list)             # (fonte, coluna) sem sinal definido
    sentinels: dict = field(default_factory=dict)
    fontes: dict = field(default_factory=dict)               # fonte -> arquivo usado (a principal primeiro)
    notes: list = field(default_factory=list)                # mensagens de leitura
    sync_notes: list = field(default_factory=list)           # (título, detalhe) de alinhamentos duvidosos
    orion_errors: list = field(default_factory=list)
    syncs: dict = field(default_factory=dict)                # fonte -> SyncResult
    load_seconds: float = 0.0
    columns: list = field(default_factory=list)              # tratamento de cada coluna original
    with_orion: bool = True
    dataset_unificado: Path | None = None                     # se veio da importação
    receita: dict | None = None

    @property
    def name(self) -> str:
        return self.ref.name

    @property
    def duration_s(self) -> float:
        return float(self.df["t_s"].iloc[-1] - self.df["t_s"].iloc[0]) if len(self.df) else 0.0

    @property
    def dt_s(self) -> float:
        return float(np.nanmedian(np.diff(self.df["t_s"]))) if len(self.df) > 2 else float("nan")

    @property
    def com_bateria(self) -> bool:
        """Tem bateria quando há colunas de células com dados."""
        return any(self.df[c].notna().any() for c in schema.cell_columns(self.df))

    def has(self, *cols) -> bool:
        return all(c in self.df and self.df[c].notna().any() for c in cols)

    def abs_time(self) -> pd.Series | None:
        if self.t0 is None:
            return None
        return pd.Timestamp(self.t0) + pd.to_timedelta(self.df["t_s"], unit="s")


@dataclass
class _Lida:
    fonte: Fonte
    path: Path
    canon: schema.CanonResult
    t0: datetime | None
    t0_estimated: bool
    tod0_s: float | None = None  # hora do dia do início (fonte Cinergia, sem data)
    offset_s: float = 0.0        # t_fonte + offset_s = t_principal
    ok: bool = True
    raw: pd.DataFrame | None = None  # colunas originais + t_s (só na importação)
    confiavel: bool = False          # alinhada com a principal por correlação confiável (direta ou em cadeia)


def _group(files: list[Path]) -> dict[str, tuple[Fonte, list[Path]]]:
    lista = fontes()
    groups: dict[str, tuple[Fonte, list[Path]]] = {}
    for f in files:
        fo = fonte_de(f, lista)
        if fo is None or fo.leitor == "ignorar":
            continue
        groups.setdefault(fo.nome, (fo, []))[1].append(f)
    # ordem das fontes = ordem em leitura.yaml
    order = {f.nome: i for i, f in enumerate(lista)}
    return dict(sorted(groups.items(), key=lambda kv: order[kv[0]]))


def _pick(fo: Fonte, files: list[Path]) -> Path:
    def size(p):
        try:
            return p.stat().st_size
        except OSError:
            return 0
    return min(files, key=lambda p: (_ext_rank(p, fo.preferir), -size(p)))


def _read(fo: Fonte, path: Path, todas_colunas: bool = False):
    if path.suffix.lower() == ".mat":
        return readers.read_mat(path)
    leitor = fo.leitor or readers.leitor_de(path)
    if leitor not in readers.LEITORES:
        raise ValueError(f"formato não reconhecido (defina 'leitor' da fonte {fo.nome})")
    if leitor == "orion":
        return readers.read_orion(path, todas_colunas=todas_colunas)
    return readers.LEITORES[leitor](path)


def load(ref: TestRef, with_orion: bool = True, progress=None, bruto: bool = False) -> Ensaio:
    """Ensaio pronto para a validação. Se a pasta tem o dataset unificado (aba
    Importação), ele é usado; senão os arquivos das fontes são lidos e
    sincronizados na hora (``bruto=True`` força isto)."""
    from . import ingest
    if not bruto and ingest.existe(ref):
        return ingest.carregar(ref, progress=progress)
    t_start = time.time()
    e = Ensaio(ref=ref, with_orion=with_orion)
    lidas = ler_fontes(ref, e, with_orion, progress)
    alinhar(e, lidas)
    _merge(e, [l for l in lidas if l.ok])
    e.fontes = {l.fonte.nome: l.path for l in lidas}
    e.notes.append("Ensaio não importado: lido direto dos arquivos das fontes (a aba Importação gera o "
                   "dataset unificado)")
    e.load_seconds = time.time() - t_start
    return e


def ler_fontes(ref: TestRef, e: Ensaio, with_orion: bool = True, progress=None,
               todas_colunas: bool = False) -> list[_Lida]:
    """Lê cada fonte de dados do ensaio como uma tabela no tempo."""
    say = progress or (lambda msg: None)
    groups = _group(ref.files)

    lidas: list[_Lida] = []
    for nome, (fo, files) in groups.items():
        path = _pick(fo, files)
        leitor = fo.leitor or (readers.leitor_de(path) if path.suffix.lower() != ".mat" else "mat")
        if leitor == "orion_erros":
            for f in files:
                try:
                    e.orion_errors += [f"{f.name}: {m}" for m in readers.read_orion_error(f)]
                except OSError:
                    pass
            continue
        if not with_orion and (nome == "orion" or leitor == "orion"):
            e.notes.append(f"Orion não lido ({path.name}): opção 'Ler Orion' desligada")
            continue
        if leitor is None and path.suffix.lower() != ".mat":
            continue       # não é um arquivo de dados (ex. perfil de entrada)
        try:
            say(f"Lendo {path.name}")
            raw = _read(fo, path, todas_colunas)
        except Exception as ex:  # noqa: BLE001 - mostra o problema sem derrubar o ensaio
            e.notes.append(f"Falha ao ler {path.name} (fonte {nome}): {ex}")
            continue
        e.notes += raw.notes
        df = raw.df
        tod0 = None
        if "tod_s" in df:
            tod = df["tod_s"].dropna()
            tod0 = float(tod.iloc[0]) if len(tod) else None
            df = df.drop(columns=["tod_s"])
        c = schema.canonicalize(df)
        e.columns += [dict(fonte=nome, **r) for r in c.columns]
        lidas.append(_Lida(fo, path, c, raw.t0, False, tod0, raw=df if todas_colunas else None))

    if not lidas:
        raise ValueError("nenhum arquivo de dados reconhecido")
    return lidas


def alinhar(e: Ensaio, lidas: list[_Lida], principal: str | None = None):
    """Escolhe a fonte principal (fica em lidas[0]) e sincroniza as outras com ela.
    ``principal``: nome da fonte escolhida na Importação; sem ele, vale a marcada como
    principal na configuração de leitura (ou a primeira lida)."""

    escolhida = next((l for l in lidas if principal and l.fonte.nome == principal), None)
    prim = escolhida or next((l for l in lidas if l.fonte.principal), lidas[0])
    if escolhida is None and not prim.fonte.principal:
        e.notes.append(f"Nenhuma fonte principal presente: {prim.fonte.nome} usada como referência de tempo")
    lidas.remove(prim)
    lidas.insert(0, prim)
    if prim.t0 is None and prim.tod0_s is not None:
        # fonte só com a hora do dia (Cinergia): a data vem de outra fonte com relógio
        # completo; sem nenhuma, da modificação do arquivo
        outra = next((l for l in lidas[1:] if l.t0 is not None and not l.t0_estimated), None)
        est = outra.t0 if outra else mtime_start(
            prim.path, float(prim.canon.df["t_s"].iloc[-1]) if len(prim.canon.df) else 0.0)
        if est is not None:
            t = datetime(est.year, est.month, est.day) + timedelta(seconds=prim.tod0_s)
            if t > est + timedelta(hours=12):
                t -= timedelta(days=1)
            elif t < est - timedelta(hours=12):
                t += timedelta(days=1)
            prim.t0, prim.t0_estimated = t, outra is None
            e.notes.append(f"{prim.path.name} só tem a hora do dia: a data ({t:%Y-%m-%d}) veio "
                           + (f"do relógio de {outra.fonte.nome}" if outra else "da modificação do arquivo"))
    if prim.t0 is None and prim.tod0_s is None:
        # o LabVIEW não grava a data: início = hora de modificação do arquivo − duração
        prim.t0 = mtime_start(prim.path, float(prim.canon.df["t_s"].iloc[-1]) if len(prim.canon.df) else 0.0)
        prim.t0_estimated = prim.t0 is not None
        if prim.t0 is not None:
            e.notes.append(f"Início estimado pela data de modificação de {prim.path.name} ({prim.t0:%Y-%m-%d %H:%M})")
    e.t0, e.t0_estimated = prim.t0, prim.t0_estimated

    # --- sincroniza as outras fontes: com a principal quando têm um sinal em comum com
    # ela; senão com uma fonte já alinhada que tenha (ex. LabVIEW sem V_mod: o Orion é
    # alinhado pelo V_mod do logger, que foi alinhado com o LabVIEW)
    feitas = [prim]
    resto = list(lidas[1:])
    while resto:
        escolha = None
        for l in resto:
            if _sync_signal(prim, l):
                escolha = (l, prim)
                break
        if escolha is None:
            for l in resto:
                bases = [b for b in feitas[1:] if b.ok and _sync_signal(b, l) and e.syncs[b.fonte.nome].reliable
                         and e.syncs[b.fonte.nome].method != "relogio"]
                bases += [b for b in feitas[1:] if b.ok and _sync_signal(b, l) and b not in bases]
                if bases:
                    escolha = (l, bases[0])
                    break
        if escolha is None:
            escolha = (resto[0], prim)
        l, base = escolha
        _sync(e, prim, l, base, base.offset_s if base is not prim else 0.0)
        res = e.syncs.get(l.fonte.nome)
        l.confiavel = bool(l.ok and res is not None and res.method != "relogio" and res.reliable
                           and (base is prim or base.confiavel))
        resto.remove(l)
        feitas.append(l)
    if e.t0_estimated:
        # uma fonte com relógio próprio e bem alinhada dá o início exato
        for l in lidas[1:]:
            res = e.syncs.get(l.fonte.nome)
            if l.confiavel and l.t0 is not None and not l.t0_estimated:
                e.t0, e.t0_estimated = l.t0 - timedelta(seconds=l.offset_s), False
                break


def _sync_signal(a: _Lida, b: _Lida) -> str | None:
    """Primeiro sinal de sincronização com dados nas duas fontes."""
    sc = _cfg().get("sincronizar") or {}
    sinais = b.fonte.sincronizar or sc.get("sinais") or []
    return next((s for s in sinais if _valid(a.canon.df, s) and _valid(b.canon.df, s)), None)


def _sync(e: Ensaio, prim: _Lida, l: _Lida, base: _Lida | None = None, base_off: float = 0.0):
    """Calcula l.offset_s (t_fonte + offset = t_principal) comparando um sinal comum com
    ``base`` (a principal ou uma fonte já alinhada com ela, deslocada de ``base_off``)."""
    sc = _cfg().get("sincronizar") or {}
    janela = float(l.fonte.janela_s or sc.get("janela_s", 600))
    nome, pnome = l.fonte.nome, prim.fonte.nome
    base = base or prim
    bnome = base.fonte.nome
    # a fonte Cinergia só tem a hora do dia: a data vem da principal
    if l.t0 is None and l.tod0_s is not None and prim.t0 is not None:
        day = datetime(prim.t0.year, prim.t0.month, prim.t0.day)
        l.t0 = day + timedelta(seconds=l.tod0_s)
        if l.t0 < prim.t0 - timedelta(hours=12):
            l.t0 += timedelta(days=1)
        l.t0_estimated = prim.t0_estimated
    adf = l.canon.df
    if l.t0 is None and l.tod0_s is None:
        l.t0 = mtime_start(l.path, float(adf["t_s"].iloc[-1]) if len(adf) else 0.0)
        l.t0_estimated = l.t0 is not None
    clock = (l.t0 - prim.t0).total_seconds() if (l.t0 is not None and prim.t0 is not None) else None
    estimado = l.t0_estimated or prim.t0_estimated
    porque_aprox = (f" O {pnome} não grava a data: o início dele foi estimado pela hora em que o arquivo foi "
                    "salvo pela última vez menos a duração do ensaio, então este alinhamento pode errar de "
                    "segundos a minutos.") if prim.t0_estimated else (
                    f" O {nome} não grava a data: o início foi estimado pela hora em que o arquivo foi salvo "
                    "pela última vez menos a duração, então pode errar de segundos a minutos.") if estimado else ""
    corrigir = " Confira no gráfico da Importação e corrija com o Ajuste manual se as curvas não coincidirem."

    ref_sig = _sync_signal(base, l)
    res = None
    if ref_sig is not None:
        bdf = base.canon.df
        tb = bdf["t_s"] + base_off
        if clock is not None:
            res = sync.xcorr_offset(tb, bdf[ref_sig], adf["t_s"], adf[ref_sig], center_s=clock, max_shift_s=janela)
        else:
            res = sync.xcorr_offset(tb, bdf[ref_sig], adf["t_s"], adf[ref_sig])
        res.sinal, res.base = ref_sig, bnome
        if res.method == "correlacao" and not res.reliable:
            amb = (f"Comparando as variações de {ref_sig} do {nome} com as do {bnome}, nenhum atraso se destaca "
                   f"(o melhor é só {res.peak_ratio:.2f}× melhor que o segundo; o normal é acima de "
                   f"{float(sc.get('razao_pico_min', 1.5)):g}×). Isso acontece quando o sinal quase não varia ou "
                   "varia igual em vários momentos.")
            if clock is not None:
                e.sync_notes.append((f"{nome}: alinhamento automático incerto (pelo relógio)",
                                     amb + " Foi usado o relógio dos arquivos." + porque_aprox + corrigir))
                res = sync.SyncResult(clock, float("nan"), "relogio")
            else:
                e.sync_notes.append((f"{nome}: alinhamento automático incerto",
                                     amb + f" Foi usado o melhor atraso ({res.offset_s:+.0f} s)." + corrigir))
        elif res.method == "nenhum":
            res = None
    if res is None:
        if clock is None:
            e.sync_notes.append((f"{nome}: não foi possível alinhar",
                                 f"O {nome} não tem relógio nem sinal em comum com as outras fontes "
                                 f"({', '.join(sc.get('sinais') or []) or 'nenhum definido'}); ficou fora do dataset."))
            l.ok = False
            e.syncs[nome] = sync.SyncResult(0.0, float("nan"), "nenhum")
            return
        res = sync.SyncResult(clock, float("nan"), "relogio")
        if ref_sig:
            motivo = (f"A comparação de {ref_sig} com o {bnome} não achou o atraso em ±{janela:.0f} s do que os "
                      "relógios dizem.")
        else:
            motivo = (f"O {nome} não tem nenhum sinal de sincronização "
                      f"({', '.join(sc.get('sinais') or []) or 'nenhum definido'}) em comum com as outras fontes.")
        if estimado or ref_sig:
            titulo = f"{nome}: alinhado só pelo relógio" + (" (início estimado)" if estimado else "")
            e.sync_notes.append((titulo, motivo + porque_aprox + corrigir))
    l.offset_s = res.offset_s
    e.syncs[nome] = res


def _valid(df: pd.DataFrame, sig: str) -> bool:
    if sig not in df:
        return False
    v = df[sig].to_numpy(dtype=float)
    ok = np.isfinite(v)
    return ok.sum() >= 10 and np.nanstd(v) > 0


def _useful(v: np.ndarray) -> bool:
    ok = np.isfinite(v)
    return ok.sum() >= 2 and (np.abs(v[ok]) > 1e-6).mean() > 0.01


def _merge(e: Ensaio, lidas: list[_Lida]):
    """Une as fontes no eixo de tempo da principal. Sinal em mais de uma fonte: vale o alias
    de maior preferência que tenha dados (empate: a fonte que vem antes)."""
    prim = lidas[0]
    t = prim.canon.df["t_s"].to_numpy(dtype=float)
    out = {"t_s": t}
    cands: dict[str, list] = {}
    for k, l in enumerate(lidas):
        c = l.canon
        for col in c.df.columns:
            if col == "t_s":
                continue
            rank = c.ranks.get(col, 10 ** 6)
            cands.setdefault(col, []).append((rank, k, l, col in c.unmapped))
    for sig, opts in cands.items():
        opts.sort(key=lambda o: (o[0], o[1]))
        chosen = None
        for rank, k, l, unm in opts:
            v = _on_grid(l, sig, t)
            if v is not None and _useful(v):
                chosen = (l, v, unm)
                break
        if chosen is None:
            l = opts[0][2]
            v = _on_grid(l, sig, t)
            if v is None:
                continue
            chosen = (l, v, opts[0][3])
        l, v, unm = chosen
        name = sig
        if unm and len(opts) > 1 and l is not prim:
            name = f"{l.fonte.nome}_{sig}"     # mesma coluna sem sinal em duas fontes
        out[name] = v
        if unm:
            e.unmapped.append((l.fonte.nome, name))
        else:
            e.mapping[sig] = f"{l.fonte.nome}: {l.canon.mapping.get(sig, sig)}"
        if sig in l.canon.sentinels:
            e.sentinels[sig] = l.canon.sentinels[sig]
    e.df = pd.DataFrame(out)


def _on_grid(l: _Lida, col: str, t: np.ndarray) -> np.ndarray | None:
    df = l.canon.df
    v = df[col].to_numpy(dtype=float)
    ta = df["t_s"].to_numpy(dtype=float) + l.offset_s
    if l.offset_s == 0.0 and len(ta) == len(t) and np.array_equal(ta, t):
        return v
    ok = np.isfinite(v) & np.isfinite(ta)
    if ok.sum() < 2:
        return None
    return np.interp(t, ta[ok], v[ok], left=np.nan, right=np.nan)


def mtime_start(path: Path, duration_s: float) -> datetime | None:
    """Início estimado = hora de modificação do arquivo (fim da gravação) − duração."""
    try:
        from zoneinfo import ZoneInfo
        tz = _cfg().get("fuso_horario", readers.LOCAL_TZ)
        end = datetime.fromtimestamp(path.stat().st_mtime, ZoneInfo(tz)).replace(tzinfo=None)
        return end - timedelta(seconds=duration_s)
    except Exception:  # noqa: BLE001
        return None
