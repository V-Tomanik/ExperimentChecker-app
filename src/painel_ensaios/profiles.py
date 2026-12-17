"""Perfis de verificação: TODAS as regras e limites vêm daqui.

Um perfil é um arquivo YAML. O app traz o perfil "Padrão"
(config/perfis/padrao.yaml); os perfis do usuário ficam em
``<pasta de configuração>/perfis/*.yaml`` e podem ser criados no app,
importados ou exportados.

Formato::

    nome: Rig réplica
    descricao: ensaios do tanque emulador
    parametros:                 # limites com nome, usados nas expressões
      vazao_min_lpm: 0.3
    variaveis:                  # expressões com nome, reutilizáveis
      aquecedor_ligado: duty_pct >= 10 and flow_lpm >= vazao_min_lpm
    regras:                     # ver rules.py (tipos) e a aba Ajuda
      - {id: U01, nome: ..., tipo: faixa, valor: T_heater_out, max: 70, nivel: erro}
    descricoes:                 # textos mostrados ao lado de parâmetros e variáveis
      vazao_min_lpm: abaixo disto a vazão conta como nula

O perfil é escolhido à mão (ao abrir a pasta ou na barra da área Ensaios).
"""
from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import config, expr, rules

PKG_DIR = config.PKG_CONFIG / "perfis"
SUBDIR = "perfis"
HEADER = ("Check profile of the Test dashboard.\n"
          "Can be edited in the app (Checks tab) or by hand. Details in the Help tab.")


@dataclass
class Profile:
    data: dict
    path: Path | None = None
    builtin: bool = False
    erros: list[str] = field(default_factory=list)

    @property
    def nome(self) -> str:
        return str(self.data.get("nome") or (self.path.stem if self.path else "unnamed"))

    @property
    def descricao(self) -> str:
        return str(self.data.get("descricao") or "")

    @property
    def regras(self) -> list[dict]:
        return self.data.setdefault("regras", []) or []

    @property
    def parametros(self) -> dict:
        p = self.data.get("parametros")
        if not isinstance(p, dict):
            p = self.data["parametros"] = {}
        return p

    @property
    def variaveis(self) -> dict:
        v = self.data.get("variaveis")
        if not isinstance(v, dict):
            v = self.data["variaveis"] = {}
        return v

    def copy(self, nome: str) -> "Profile":
        d = copy.deepcopy(self.data)
        d["nome"] = nome
        return Profile(d)


def validate(data: dict) -> list[str]:
    errs = []
    if not isinstance(data, dict):
        return ["the file does not contain a profile (expected a YAML dictionary)"]
    if not data.get("nome"):
        errs.append("missing 'nome'")
    ids = []
    for i, r in enumerate(data.get("regras") or [], 1):
        if not isinstance(r, dict):
            errs.append(f"rule {i}: invalid format")
            continue
        ids.append(r.get("id"))
        errs += [f"rule {r.get('id', i)}: {m}" for m in rules.validate(r)]
    dup = {x for x in ids if ids.count(x) > 1}
    if dup:
        errs.append(f"repeated codes: {', '.join(map(str, dup))}")
    for k, v in (data.get("parametros") or {}).items():
        if not _ident(k):
            errs.append(f"parameter with an invalid name: {k!r}")
        elif not isinstance(v, (int, float)) or isinstance(v, bool):
            try:
                expr.parse(v)
            except expr.ExprError as ex:
                errs.append(f"parameter {k}: {ex}")
    for k, v in (data.get("variaveis") or {}).items():
        if not _ident(k):
            errs.append(f"variable with an invalid name: {k!r}")
            continue
        try:
            expr.parse(v)
        except expr.ExprError as ex:
            errs.append(f"variable {k}: {ex}")
    for k in ("parametros", "variaveis", "descricoes"):
        if k in data and data[k] is not None and not isinstance(data[k], dict):
            errs.append(f"'{k}' must be a dictionary")
    return errs


def modernizar(data: dict) -> bool:
    """Passa as expressões escritas com e / ou / não para and / or / not (estilo Python).
    Só muda o perfil em memória; o arquivo é regravado quando o perfil for salvo."""
    mudou = False

    def conv(v):
        nonlocal mudou
        n = expr.to_python(v)
        mudou |= n != v
        return n

    for sec in ("parametros", "variaveis"):
        d = data.get(sec)
        if isinstance(d, dict):
            for k, v in d.items():
                d[k] = conv(v)
    for r in data.get("regras") or []:
        if not isinstance(r, dict) or r.get("tipo") not in rules.TIPOS:
            continue
        for key, _lab, kind, *_ in rules.fields(r["tipo"]):
            if kind in ("expr", "escalar", "num") and isinstance(r.get(key), str):
                r[key] = conv(r[key])
    return mudou


def uso(data: dict) -> dict[str, list[str]]:
    """Onde cada parâmetro e variável aparece: códigos das regras (expressões e mensagens)
    e nomes das variáveis/parâmetros que o usam. Lista vazia = não usado."""
    par = dict(data.get("parametros") or {})
    var = dict(data.get("variaveis") or {})
    nomes = list(par) + [v for v in var if v not in par]
    pats = {n: re.compile(rf"(?<![\w.]){re.escape(str(n))}(?!\w)") for n in nomes}
    out: dict[str, list[str]] = {n: [] for n in nomes}
    for r in data.get("regras") or []:
        if not isinstance(r, dict):
            continue
        txt = " ".join(str(v) for k, v in r.items() if k not in ("id", "nome", "categoria", "nivel", "tipo"))
        rid = str(r.get("id", "?")) + ("" if r.get("ativa", True) else " (desligada)")
        for n, pat in pats.items():
            if pat.search(txt):
                out[n].append(rid)
    for k, v in list(par.items()) + list(var.items()):
        for n, pat in pats.items():
            if n != k and pat.search(str(v)):
                out[n].append(str(k))
    return out


def _ident(k) -> bool:
    return bool(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", str(k)))


def _read(path: Path, builtin: bool) -> Profile:
    try:
        data = config.read_yaml(path)
        if isinstance(data, dict):
            modernizar(data)
        p = Profile(data if isinstance(data, dict) else {}, path, builtin)
        p.erros = validate(data)
    except Exception as ex:  # noqa: BLE001 - mostra o arquivo com defeito em vez de quebrar
        p = Profile({"nome": path.stem}, path, builtin, [f"could not be read: {ex}"])
    return p


def user_dir(create: bool = False) -> Path:
    d = config.user_dir() / SUBDIR
    if create:
        d.mkdir(parents=True, exist_ok=True)
    return d


def list_profiles() -> list[Profile]:
    """Perfis do pacote e das pastas de configuração. Mesmo nome: o da pasta do usuário vence."""
    found: dict[str, Profile] = {}
    for f in sorted(PKG_DIR.glob("*.yaml")):
        p = _read(f, True)
        found[p.nome] = p
    for d in config.search_dirs():
        for f in sorted((d / SUBDIR).glob("*.y*ml")) if (d / SUBDIR).is_dir() else []:
            p = _read(f, False)
            if p.erros and p.nome in found and not found[p.nome].erros:
                # cópia antiga com erros (ex. salva por outra versão do app): não esconde o
                # perfil que funciona; aparece com outro nome para ser corrigida ou excluída
                p.data["nome"] = f"{p.nome} (copy with errors)"
            found[p.nome] = p
    return sorted(found.values(), key=lambda p: (not p.builtin, p.nome.lower()))


def get(nome: str) -> Profile | None:
    return next((p for p in list_profiles() if p.nome == nome), None)


DEFAULT = "Default"


def default() -> Profile:
    return get(DEFAULT) or Profile({"nome": DEFAULT}, builtin=True)


def get_or_default(nome: str | None) -> Profile:
    """Perfil pelo nome; sem nome (ou nome que não existe) usa o Padrão."""
    return (get(nome) if nome else None) or default()


def slug(nome: str) -> str:
    s = re.sub(r"[^\w\-]+", "_", nome.strip(), flags=re.UNICODE).strip("_")
    return s or "perfil"


def save(p: Profile) -> Path:
    """Grava na pasta de perfis do usuário (perfis do pacote viram uma cópia lá)."""
    errs = validate(p.data)
    if errs:
        raise ValueError("; ".join(errs))
    if p.builtin or p.path is None or not p.path.is_relative_to(config.user_dir()):
        p.path = user_dir(create=True) / f"{slug(p.nome)}.yaml"
        p.builtin = False
    config.write_yaml(p.path, p.data, HEADER)
    return p.path


def delete(p: Profile) -> None:
    if p.builtin or p.path is None:
        raise ValueError("the profile that ships with the app cannot be deleted (make a copy and edit it)")
    p.path.unlink()


def import_file(src) -> Profile:
    data = config.read_yaml(src)
    errs = validate(data)
    if errs:
        raise ValueError("Profile with problems:\n- " + "\n- ".join(errs))
    p = Profile(data)
    save(p)
    return p


def export(p: Profile, dest) -> Path:
    config.write_yaml(dest, p.data, HEADER)
    return Path(dest)


def next_rule_id(p: Profile) -> str:
    used = {str(r.get("id")) for r in p.regras}
    i = 1
    while f"U{i:02d}" in used:
        i += 1
    return f"U{i:02d}"
