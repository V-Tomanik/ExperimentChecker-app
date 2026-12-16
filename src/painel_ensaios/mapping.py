"""Mapeamento de colunas definido pelo usuário (arquivo mapeamento.yaml).

Os aliases de config/signals.yaml resolvem a maioria das colunas. Este arquivo
fica por cima deles e permite, sem programar:

* mandar uma coluna para um sinal canônico (ou para um sinal novo);
* ignorar uma coluna;
* corrigir escala e offset (valor = bruto × escala + offset);
* limitar a regra a alguns ensaios, por padrão de nome (ex. ``a00*``, ``p03*``).

Formato::

    sinais:                       # sinais novos (opcional)
      T_minha:
        label: Minha temperatura
        unit: °C
        group: laco
    colunas:
      - coluna: CAUDAL_VOLUM      # nome original (aceita * e ?)
        sinal: flow_lpm
        escopo: "a01*"            # padrão do nome do ensaio ("*" = todos)
        escala: 1.0
        offset: 5.0
        nota: medidor com zero em -5 L/min
      - coluna: T4
        ignorar: true
"""
from __future__ import annotations

import fnmatch
import re
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from pathlib import Path

from . import config

FILE = "mapeamento.yaml"
HEADER = ("Mapeamento de colunas do Painel de ensaios.\n"
          "Gerado pelo app (aba Mapeamento); pode ser editado à mão.\n"
          "valor = bruto * escala + offset. 'escopo' é um padrão do nome do ensaio (* = todos).")


def _norm(name: str) -> str:
    return re.sub(r"[\s_()\[\]]+", "", str(name)).lower()


@dataclass
class MapRule:
    coluna: str
    sinal: str | None = None
    escopo: str = "*"
    ignorar: bool = False
    escala: float = 1.0
    offset: float = 0.0
    nota: str = ""

    @classmethod
    def from_dict(cls, d: dict) -> "MapRule":
        if "coluna" not in d:
            raise ValueError(f"regra de mapeamento sem 'coluna': {d}")
        return cls(coluna=str(d["coluna"]), sinal=d.get("sinal") or None, escopo=str(d.get("escopo") or "*"),
                   ignorar=bool(d.get("ignorar", False)), escala=float(d.get("escala", 1.0) or 1.0),
                   offset=float(d.get("offset", 0.0) or 0.0), nota=str(d.get("nota") or ""))

    def as_dict(self) -> dict:
        d = asdict(self)
        # grava só o que difere do padrão, para o arquivo ficar legível
        out = {"coluna": d["coluna"]}
        if self.ignorar:
            out["ignorar"] = True
        else:
            out["sinal"] = self.sinal
        if self.escopo != "*":
            out["escopo"] = self.escopo
        if self.escala != 1.0:
            out["escala"] = self.escala
        if self.offset != 0.0:
            out["offset"] = self.offset
        if self.nota:
            out["nota"] = self.nota
        return out

    def applies_to(self, test_name: str) -> bool:
        return fnmatch.fnmatch(test_name.lower(), self.escopo.lower())

    def matches(self, col: str) -> bool:
        pat = self.coluna
        if any(ch in pat for ch in "*?["):
            return fnmatch.fnmatch(str(col).strip().lower(), pat.lower())
        return _norm(col) == _norm(pat)

    @property
    def especificidade(self) -> int:
        return len(self.escopo.replace("*", "").replace("?", ""))


@dataclass
class MapDoc:
    sinais: dict = field(default_factory=dict)
    colunas: list[MapRule] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"sinais": self.sinais, "colunas": [r.as_dict() for r in self.colunas]}


def parse(data: dict) -> MapDoc:
    data = data or {}
    sinais = data.get("sinais") or {}
    if not isinstance(sinais, dict):
        raise ValueError("'sinais' deve ser um dicionário nome -> {label, unit, group}")
    for k in sinais:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", str(k)):
            raise ValueError(f"nome de sinal inválido: {k!r} (use letras, números e _; sem espaços)")
    cols = [MapRule.from_dict(d) for d in (data.get("colunas") or [])]
    return MapDoc(dict(sinais), cols)


@lru_cache(maxsize=None)
def load() -> MapDoc:
    """Junta os mapeamento.yaml de todas as pastas de configuração (o último vence)."""
    doc = MapDoc()
    for d in config.search_dirs():
        f = d / FILE
        if f.is_file():
            part = parse(config.read_yaml(f))
            doc.sinais.update(part.sinais)
            doc.colunas.extend(part.colunas)
    return doc


def user_file() -> Path:
    return config.user_dir() / FILE


def load_user() -> MapDoc:
    f = user_file()
    return parse(config.read_yaml(f)) if f.is_file() else MapDoc()


def save_user(doc: MapDoc) -> Path:
    f = config.user_dir(create=True) / FILE
    config.write_yaml(f, doc.as_dict(), HEADER)
    config.reload()
    return f


def upsert(doc: MapDoc, rule: MapRule) -> None:
    """Troca a regra de mesma coluna e escopo, ou acrescenta."""
    for i, r in enumerate(doc.colunas):
        if _norm(r.coluna) == _norm(rule.coluna) and r.escopo.lower() == rule.escopo.lower():
            doc.colunas[i] = rule
            return
    doc.colunas.append(rule)


def remove(doc: MapDoc, coluna: str, escopo: str) -> bool:
    n = len(doc.colunas)
    doc.colunas = [r for r in doc.colunas
                   if not (_norm(r.coluna) == _norm(coluna) and r.escopo.lower() == escopo.lower())]
    return len(doc.colunas) != n


def import_file(src, replace: bool = False) -> tuple[Path, int]:
    """Importa um arquivo de mapeamento para a pasta do usuário. Devolve (arquivo, nº de regras)."""
    new = parse(config.read_yaml(src))
    doc = MapDoc() if replace else load_user()
    doc.sinais.update(new.sinais)
    for r in new.colunas:
        upsert(doc, r)
    return save_user(doc), len(new.colunas)


def export(dest, doc: MapDoc | None = None) -> Path:
    doc = doc or load()
    config.write_yaml(dest, doc.as_dict(), HEADER)
    return Path(dest)


def rules_for(test_name: str | None) -> list[MapRule]:
    rules = [r for r in load().colunas if test_name is None or r.applies_to(test_name)]
    # mais específico primeiro; entre iguais, o definido por último vence
    idx = {id(r): i for i, r in enumerate(rules)}
    return sorted(rules, key=lambda r: (-r.especificidade, -idx[id(r)]))


def find(rules: list[MapRule], col: str) -> MapRule | None:
    for r in rules:
        if r.matches(col):
            return r
    return None


config.on_reload(load.cache_clear)
