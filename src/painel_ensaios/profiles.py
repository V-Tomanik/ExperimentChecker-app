"""Perfis de verificação: TODAS as regras e limites vêm daqui.

Um perfil é um arquivo YAML. O app traz o perfil "Padrão"
(config/perfis/padrao.yaml); os perfis do usuário ficam em
``<pasta de configuração>/perfis/*.yaml`` e podem ser criados no app,
importados ou exportados.

Formato::

    nome: Rig réplica
    descricao: ensaios do tanque emulador
    aplica_a:
      ensaios: ["r*", "T*"]     # padrões do nome do ensaio
      tipos: [labview]          # tipos de ensaio (vazio = todos)
    prioridade: 10              # maior vence quando dois perfis servem
    parametros:                 # limites com nome, usados nas expressões
      vazao_min_lpm: 0.3
    variaveis:                  # expressões com nome, reutilizáveis
      aquecedor_ligado: duty_pct >= 10 e flow_lpm >= vazao_min_lpm
    regras:                     # ver rules.py (tipos) e a aba Ajuda
      - {id: U01, nome: ..., tipo: faixa, valor: T_heater_out, max: 70, nivel: erro}
    calor:                      # opcional: sobrepõe elementos/balanços do thermal.yaml
      elements: {...}
"""
from __future__ import annotations

import copy
import fnmatch
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import config, expr, rules

PKG_DIR = config.PKG_CONFIG / "perfis"
SUBDIR = "perfis"
AUTO = "Automático"
HEADER = ("Perfil de verificação do Painel de ensaios.\n"
          "Pode ser editado no app (aba Verificações) ou à mão. Detalhes na aba Ajuda.")


@dataclass
class Profile:
    data: dict
    path: Path | None = None
    builtin: bool = False
    erros: list[str] = field(default_factory=list)

    @property
    def nome(self) -> str:
        return str(self.data.get("nome") or (self.path.stem if self.path else "sem nome"))

    @property
    def descricao(self) -> str:
        return str(self.data.get("descricao") or "")

    @property
    def prioridade(self) -> float:
        try:
            return float(self.data.get("prioridade", 0))
        except (TypeError, ValueError):
            return 0.0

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

    def matches(self, name: str, family: str) -> bool:
        ap = self.data.get("aplica_a") or {}
        pats = ap.get("ensaios") or ["*"]
        tipos = ap.get("tipos") or []
        if tipos and family not in tipos:
            return False
        return any(fnmatch.fnmatch(name.lower(), str(p).lower()) for p in pats)

    def thermal(self) -> dict:
        return config.deep_merge(config.load("thermal"), self.data.get("calor") or {})

    def copy(self, nome: str) -> "Profile":
        d = copy.deepcopy(self.data)
        d["nome"] = nome
        d.setdefault("prioridade", 0)
        return Profile(d)


def validate(data: dict) -> list[str]:
    errs = []
    if not isinstance(data, dict):
        return ["o arquivo não contém um perfil (esperado um dicionário YAML)"]
    if not data.get("nome"):
        errs.append("falta 'nome'")
    ids = []
    for i, r in enumerate(data.get("regras") or [], 1):
        if not isinstance(r, dict):
            errs.append(f"regra {i}: formato inválido")
            continue
        ids.append(r.get("id"))
        errs += [f"regra {r.get('id', i)}: {m}" for m in rules.validate(r)]
    dup = {x for x in ids if ids.count(x) > 1}
    if dup:
        errs.append(f"códigos repetidos: {', '.join(map(str, dup))}")
    for k, v in (data.get("parametros") or {}).items():
        if not _ident(k):
            errs.append(f"parâmetro com nome inválido: {k!r}")
        elif not isinstance(v, (int, float)) or isinstance(v, bool):
            try:
                expr.parse(v)
            except expr.ExprError as ex:
                errs.append(f"parâmetro {k}: {ex}")
    for k, v in (data.get("variaveis") or {}).items():
        if not _ident(k):
            errs.append(f"variável com nome inválido: {k!r}")
            continue
        try:
            expr.parse(v)
        except expr.ExprError as ex:
            errs.append(f"variável {k}: {ex}")
    for k in ("parametros", "variaveis", "calor", "aplica_a"):
        if k in data and data[k] is not None and not isinstance(data[k], dict):
            errs.append(f"'{k}' deve ser um dicionário")
    return errs


def _ident(k) -> bool:
    return bool(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", str(k)))


def _read(path: Path, builtin: bool) -> Profile:
    try:
        data = config.read_yaml(path)
        p = Profile(data if isinstance(data, dict) else {}, path, builtin)
        p.erros = validate(data)
    except Exception as ex:  # noqa: BLE001 - mostra o arquivo com defeito em vez de quebrar
        p = Profile({"nome": path.stem}, path, builtin, [f"não foi possível ler: {ex}"])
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
            found[p.nome] = p
    return sorted(found.values(), key=lambda p: (not p.builtin, p.nome.lower()))


def get(nome: str) -> Profile | None:
    return next((p for p in list_profiles() if p.nome == nome), None)


def default() -> Profile:
    return get("Padrão") or Profile({"nome": "Padrão"}, builtin=True)


def select(name: str, family: str, forced: str | None = None) -> Profile:
    """Perfil para um ensaio: o escolhido à mão ou o de maior prioridade que se aplica."""
    if forced and forced != AUTO:
        p = get(forced)
        if p is not None:
            return p
    cands = [p for p in list_profiles() if not p.erros and p.matches(name, family)]
    if not cands:
        return default()
    return max(cands, key=lambda p: (p.prioridade, not p.builtin))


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
        raise ValueError("o perfil que vem com o app não pode ser apagado (crie uma cópia e edite)")
    p.path.unlink()


def import_file(src) -> Profile:
    data = config.read_yaml(src)
    errs = validate(data)
    if errs:
        raise ValueError("Perfil com problemas:\n- " + "\n- ".join(errs))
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
