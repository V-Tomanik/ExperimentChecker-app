"""Importação: junta as fontes de dados de um ensaio num dataset unificado.

Equivale ao DataProcess.m: cada fonte é lida, alinhada com a principal
(automático pela variação de V_mod, mais um ajuste manual), cortada,
reamostrada num passo fixo (interpolação linear) e unida. O resultado vai para
a própria pasta do ensaio:

- ``<ensaio>_unifiedDataset.csv``  lido pelo app (validação);
- ``<ensaio>_unifiedDataset.mat``  para o MATLAB (struct com uma coluna por campo);
- ``<ensaio>_unifiedDataset.yaml`` receita: alinhamentos, cortes, descrição e
  observações. Reimportar reaproveita a receita.

As colunas guardam os nomes ORIGINAIS de cada arquivo. Os nomes padrão (sinais)
só são aplicados na validação. Os arquivos das fontes nunca são alterados.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from . import __version__, model, schema, sync

SUFIXO = "_unifiedDataset"


# ------------------------------------------------------------------ caminhos
def base(ref: model.TestRef) -> str:
    return ref.name.split("/")[-1]


def caminhos(ref: model.TestRef) -> dict[str, Path]:
    b = ref.folder / f"{base(ref)}{SUFIXO}"
    return {"csv": b.with_suffix(".csv"), "mat": b.with_suffix(".mat"), "receita": b.with_suffix(".yaml")}


def existe(ref: model.TestRef) -> bool:
    return caminhos(ref)["csv"].is_file()


def ler_receita(ref: model.TestRef) -> dict | None:
    p = caminhos(ref)["receita"]
    if not p.is_file():
        return None
    try:
        return yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return None


# ------------------------------------------------------------------ plano
@dataclass
class FonteImp:
    nome: str
    path: Path
    raw: pd.DataFrame                 # colunas originais + t_s (segundos desde o início da fonte)
    ref_df: pd.DataFrame              # t_s + sinais (para conferir o alinhamento)
    principal: bool = False
    t0: datetime | None = None
    auto_s: float = 0.0               # alinhamento automático (t_fonte + deslocamento = t_principal)
    ajuste_s: float = 0.0             # correção manual somada ao automático
    usar: bool = True
    metodo: str = ""
    descricao: str = ""               # como foi alinhada
    alinhavel: bool = True

    @property
    def deslocamento_s(self) -> float:
        return self.auto_s + self.ajuste_s

    @property
    def duracao_s(self) -> float:
        t = self.raw["t_s"].to_numpy(dtype=float)
        return float(np.nanmax(t) - np.nanmin(t)) if len(t) else 0.0


@dataclass
class Importacao:
    ref: model.TestRef
    fontes: list[FonteImp] = field(default_factory=list)    # a principal primeiro
    t0: datetime | None = None                               # início absoluto da principal
    t0_estimado: bool = False
    notas: list = field(default_factory=list)
    alertas: list = field(default_factory=list)              # (título, detalhe) de alinhamento
    descricao: str = ""
    observacoes: str = ""
    passo_s: float = 1.0
    inicio_s: float = 0.0                                    # corte, no tempo da principal
    fim_s: float | None = None
    receita: dict | None = None                              # receita existente (se havia)

    @property
    def principal(self) -> FonteImp:
        return self.fontes[0]

    @property
    def fim_efetivo(self) -> float:
        return float(self.fim_s) if self.fim_s is not None else self.principal.duracao_s


def principal_da_receita(rec: dict | None) -> str | None:
    return next((n for n, s in ((rec or {}).get("fontes") or {}).items()
                 if isinstance(s, dict) and s.get("principal")), None)


def planejar(ref: model.TestRef, with_orion: bool = True, progress=None,
             principal: str | None = None) -> Importacao:
    """Lê as fontes e calcula o alinhamento automático. Aplica a receita, se existir.
    ``principal``: fonte usada como referência de tempo (padrão: a da receita; sem receita,
    a marcada como principal na configuração de leitura)."""
    e = model.Ensaio(ref=ref, with_orion=with_orion)
    rec = ler_receita(ref)
    lidas = model.ler_fontes(ref, e, with_orion, progress, todas_colunas=True)
    model.alinhar(e, lidas, principal or principal_da_receita(rec))
    imp = Importacao(ref=ref, t0=e.t0, t0_estimado=e.t0_estimated, notas=list(e.notes),
                     alertas=list(e.sync_notes))
    for k, l in enumerate(lidas):
        res = e.syncs.get(l.fonte.nome)
        raw = l.raw if l.raw is not None else l.canon.df
        raw = raw[np.isfinite(raw["t_s"].to_numpy(dtype=float))].sort_values("t_s", kind="stable")
        sinais = [c for c in l.canon.df.columns if c != "t_s" and c not in l.canon.unmapped]
        imp.fontes.append(FonteImp(
            l.fonte.nome, l.path, raw.reset_index(drop=True), l.canon.df[["t_s"] + sinais],
            principal=(k == 0), t0=l.t0, auto_s=float(l.offset_s) if k else 0.0, usar=l.ok,
            metodo=(res.method if res else "reference"),
            descricao=("time reference" if k == 0 else res.describe() if res else ""),
            alinhavel=l.ok))
    if rec:
        aplicar_receita(imp, rec)
    return imp


def aplicar_receita(imp: Importacao, rec: dict):
    imp.receita = rec
    imp.descricao = str(rec.get("descricao") or "")
    imp.observacoes = str(rec.get("observacoes") or "")
    imp.passo_s = float(rec.get("passo_s") or imp.passo_s)
    corte = rec.get("corte") or {}
    imp.inicio_s = float(corte.get("inicio_s") or 0.0)
    imp.fim_s = None if corte.get("fim_s") is None else float(corte["fim_s"])
    fr = rec.get("fontes") or {}
    antiga = principal_da_receita(rec)
    if antiga and antiga != imp.principal.nome:
        # outra referência de tempo: cortes e ajustes da receita não valem mais
        imp.inicio_s, imp.fim_s = 0.0, None
        imp.alertas.append((f"The main source changed from {antiga} to {imp.principal.nome}",
                            "The start/end cuts and the manual adjustments in the recipe were in the time of the "
                            "old main source and were reset. Check and save again."))
        for f in imp.fontes:
            spec = fr.get(f.nome) or {}
            if "usar" in spec:
                f.usar = bool(spec["usar"]) and (f.alinhavel or f.principal)
        return
    for f in imp.fontes:
        spec = fr.get(f.nome)
        if not spec:
            continue
        f.ajuste_s = float(spec.get("ajuste_manual_s") or 0.0)
        if "usar" in spec:
            f.usar = bool(spec["usar"]) and (f.alinhavel or f.principal)


# ------------------------------------------------------------------ dataset
def construir(imp: Importacao, progress=None) -> tuple[pd.DataFrame, dict]:
    """Dataset no passo fixo, do corte de início ao de fim. Devolve (df, colunas),
    com colunas = {nome no dataset: {fonte, coluna original}}."""
    say = progress or (lambda m: None)
    passo = float(imp.passo_s)
    if passo <= 0:
        raise ValueError("the resampling step must be greater than zero")
    ini, fim = float(imp.inicio_s), imp.fim_efetivo
    if fim <= ini:
        raise ValueError("the end of the cut must be after the start")
    t = np.round(np.arange(ini, fim + passo * 1e-6, passo), 9)
    out: dict[str, np.ndarray] = {}
    if imp.t0 is not None:
        t0 = pd.Timestamp(imp.t0)
        out["Time"] = (t0 + pd.to_timedelta(t, unit="s")).strftime("%Y-%m-%d %H:%M:%S.%f").str[:-3].to_numpy()
    out["t_s"] = t - ini
    colunas: dict[str, dict] = {}
    for f in imp.fontes:
        if not f.usar:
            continue
        say(f"Merging {f.nome}")
        ta = f.raw["t_s"].to_numpy(dtype=float) + f.deslocamento_s
        for col in f.raw.columns:
            if col == "t_s":
                continue
            v = pd.to_numeric(f.raw[col], errors="coerce").to_numpy(dtype=float)
            ok = np.isfinite(v) & np.isfinite(ta)
            if ok.sum() < 2:
                continue
            nome = str(col)
            if nome in out:
                nome = f"{col}_{f.nome}"
            k = 2
            while nome in out:
                nome, k = f"{col}_{f.nome}{k}", k + 1
            out[nome] = np.interp(t, ta[ok], v[ok], left=np.nan, right=np.nan)
            colunas[nome] = {"fonte": f.nome, "coluna": str(col)}
    return pd.DataFrame(out), colunas


def nome_matlab(s: str) -> str:
    """Como o readtable do MATLAB ('Pack Amperage (Current)' -> 'PackAmperage_Current_')."""
    s = re.sub(r"\s+(\S)", lambda m: m.group(1).upper(), str(s).strip())
    s = re.sub(r"[^A-Za-z0-9_]", "_", s)
    if not re.match(r"[A-Za-z]", s):
        s = "x" + s
    return s[:63]


MATLAB_USO = ("S = load('<arquivo>.mat'); T = struct2table(S.unifiedDataset); "
              "TT = table2timetable(T, 'RowTimes', datetime(S.inicio) + seconds(T.t_s));")


def salvar(imp: Importacao, df: pd.DataFrame, colunas: dict, progress=None) -> dict[str, Path]:
    say = progress or (lambda m: None)
    p = caminhos(imp.ref)
    say(f"Writing {p['csv'].name}")
    df.to_csv(p["csv"], index=False, float_format="%.10g")

    say(f"Writing {p['mat'].name}")
    from scipy.io import savemat
    campos, usados = {}, set()
    nomes_orig = []
    for c in df.columns:
        if c == "Time":
            continue
        n, k = nome_matlab(c), 1
        while n in usados:
            n, k = f"{nome_matlab(c)[:60]}_{k}", k + 1
        usados.add(n)
        campos[n] = df[c].to_numpy(dtype=float).reshape(-1, 1)
        nomes_orig.append([n, str(c)])
    inicio = df["Time"].iloc[0] if "Time" in df and len(df) else ""
    savemat(p["mat"], {"unifiedDataset": campos, "inicio": inicio,
                       "nomes": np.array(nomes_orig, dtype=object)},
            do_compression=True, long_field_names=True, oned_as="column")

    rec = receita(imp, df, colunas)
    cab = ("# Recipe of the unified dataset (written by the Test dashboard).\n"
           "# Reimporting the test reuses descricao, observacoes, corte, passo and the\n"
           "# manual adjustments of each source. dataset t = main source t - corte.inicio_s;\n"
           "# source t + deslocamento_s = main source t.\n"
           f"# MATLAB: {MATLAB_USO}\n")
    p["receita"].write_text(cab + yaml.safe_dump(rec, allow_unicode=True, sort_keys=False, width=110),
                            encoding="utf-8")
    imp.receita = rec
    return p


def receita(imp: Importacao, df: pd.DataFrame, colunas: dict) -> dict:
    fontes = {}
    for f in imp.fontes:
        fontes[f.nome] = {
            "arquivo": f.path.name, "principal": f.principal, "usar": f.usar,
            "alinhamento_auto_s": round(f.auto_s, 3), "ajuste_manual_s": round(f.ajuste_s, 3),
            "deslocamento_s": round(f.deslocamento_s, 3), "metodo": f.metodo, "como": f.descricao,
        }
    return {
        "ensaio": imp.ref.name,
        "descricao": imp.descricao,
        "observacoes": imp.observacoes,
        "criado": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "versao_app": __version__,
        "inicio": str(df["Time"].iloc[0]) if "Time" in df and len(df) else None,
        "inicio_estimado": bool(imp.t0_estimado),
        "passo_s": float(imp.passo_s),
        "corte": {"inicio_s": round(float(imp.inicio_s), 3),
                  "fim_s": None if imp.fim_s is None else round(float(imp.fim_s), 3)},
        "amostras": int(len(df)),
        "fontes": fontes,
        "alertas_alinhamento": [{"titulo": a, "detalhe": b} for a, b in imp.alertas],
        "notas": list(imp.notas),
        "colunas": colunas,
    }


def importar(ref: model.TestRef, with_orion: bool = True, progress=None,
             imp: Importacao | None = None, principal: str | None = None) -> dict[str, Path]:
    """Planeja (se preciso), constrói e grava. Usado em lote e pela linha de comando."""
    imp = imp or planejar(ref, with_orion, progress, principal)
    df, cols = construir(imp, progress)
    return salvar(imp, df, cols, progress)


# ------------------------------------------------------------------ validação
def carregar(ref: model.TestRef, progress=None) -> model.Ensaio:
    """Lê o dataset unificado para a validação: as colunas originais viram sinais
    (aliases de signals.yaml, por fonte) e as fontes já estão alinhadas."""
    t_start = time.time()
    p = caminhos(ref)
    (progress or (lambda m: None))(f"Reading {p['csv'].name}")
    df = pd.read_csv(p["csv"], low_memory=False)
    rec = ler_receita(ref) or {}
    e = model.Ensaio(ref=ref)
    t0 = None
    if rec.get("inicio"):
        t0 = pd.Timestamp(rec["inicio"]).to_pydatetime()
    elif "Time" in df and len(df):
        t0 = pd.Timestamp(df["Time"].iloc[0]).to_pydatetime()
    e.t0, e.t0_estimated = t0, bool(rec.get("inicio_estimado"))
    df = df.drop(columns=[c for c in ("Time",) if c in df])

    cols = rec.get("colunas") or {}
    fr = rec.get("fontes") or {}
    ordem = list(fr) or ["unificado"]
    grupos: dict[str, dict] = {}
    for c in df.columns:
        if c == "t_s":
            continue
        info = cols.get(c) or {"fonte": "unificado", "coluna": c}
        grupos.setdefault(info["fonte"], {})[info["coluna"]] = df[c]
    lidas = []
    for nome in sorted(grupos, key=lambda n: ordem.index(n) if n in ordem else len(ordem)):
        raw = pd.DataFrame(grupos[nome])
        raw["t_s"] = df["t_s"].to_numpy(dtype=float)
        c = schema.canonicalize(raw)
        e.columns += [dict(fonte=nome, **r) for r in c.columns]
        fo = model.Fonte(nome, ".", principal=bool((fr.get(nome) or {}).get("principal")))
        lidas.append(model._Lida(fo, Path((fr.get(nome) or {}).get("arquivo", p["csv"].name)), c, None, False))
    if not lidas:
        raise ValueError(f"{p['csv'].name} has no data columns")
    model._merge(e, lidas)
    e.fontes = {n: ref.folder / (fr[n].get("arquivo") or "") for n in fr if (fr[n] or {}).get("usar", True)} \
        or {"unificado": p["csv"]}
    for n, spec in fr.items():
        if spec.get("principal") or not spec.get("usar", True):
            continue
        aj = float(spec.get("ajuste_manual_s") or 0.0)
        txt = str(spec.get("como") or spec.get("metodo") or "")
        if aj:
            txt += f"; manual adjustment {aj:+g} s (total {float(spec.get('deslocamento_s') or 0):+.0f} s)"
        e.syncs[n] = sync.SyncResult(float(spec.get("deslocamento_s") or 0.0), float("nan"),
                                     str(spec.get("metodo") or "relogio"), texto=txt)
    e.sync_notes = [(a.get("titulo", ""), a.get("detalhe", "")) for a in rec.get("alertas_alinhamento") or []]
    e.notes = [str(n) for n in rec.get("notas") or [] if not str(n).startswith(("Ensaio não importado", "Test not imported"))]
    for f in ref.files:
        fo = model.fonte_de(f)
        if fo is not None and fo.leitor == "orion_erros":
            try:
                e.orion_errors += [f"{f.name}: {m}" for m in model.readers.read_orion_error(f)]
            except OSError:
                pass
    e.dataset_unificado = p["csv"]
    e.receita = rec
    e.load_seconds = time.time() - t_start
    return e


def resumo_receita(rec: dict | None) -> str:
    if not rec:
        return ""
    corte = rec.get("corte") or {}
    fim = corte.get("fim_s")
    return (f"imported on {rec.get('criado', '?')} · step {rec.get('passo_s', '?')} s · "
            f"cut {corte.get('inicio_s', 0):g}–{'end' if fim is None else f'{fim:g}'} s · "
            f"{rec.get('amostras', '?')} samples")
