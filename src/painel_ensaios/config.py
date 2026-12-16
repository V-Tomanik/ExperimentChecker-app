"""Carrega a configuração (YAML) do pacote e aplica sobreposições do usuário.

Ordem de busca (o último vence, chave a chave):
1. arquivos dentro do pacote (painel_ensaios/config/*.yaml)
2. ~/.painel_ensaios/*.yaml
3. pasta "painel_config" ao lado do executável (ou do diretório atual)
"""
from __future__ import annotations

import copy
import sys
from functools import lru_cache
from pathlib import Path

import yaml

PKG_CONFIG = Path(__file__).resolve().parent / "config"
FILES = ("signals", "thermal", "rules")


def _user_dirs() -> list[Path]:
    dirs = [Path.home() / ".painel_ensaios"]
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable).resolve()
        dirs.append(exe.parent / "painel_config")
        # .app no macOS: Contents/MacOS/<exe> -> pasta que contém o .app
        if exe.parent.name == "MacOS":
            dirs.append(exe.parents[3] / "painel_config")
    dirs.append(Path.cwd() / "painel_config")
    return dirs


def deep_merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


@lru_cache(maxsize=None)
def load(name: str) -> dict:
    if name not in FILES:
        raise KeyError(name)
    with open(PKG_CONFIG / f"{name}.yaml", encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh) or {}
    for d in _user_dirs():
        f = d / f"{name}.yaml"
        if f.is_file():
            with open(f, encoding="utf-8") as fh:
                cfg = deep_merge(cfg, yaml.safe_load(fh) or {})
    return cfg


def reload() -> None:
    load.cache_clear()
