"""Carrega a configuração (YAML) do pacote e aplica sobreposições do usuário.

Ordem de busca (o último vence, chave a chave):
1. arquivos dentro do pacote (painel_ensaios/config/*.yaml)
2. ~/.painel_ensaios/*.yaml
3. pasta "painel_config" ao lado do executável (ou do diretório atual)
4. a pasta de configuração escolhida no app (``set_user_dir``), onde o app
   também grava perfis (perfis/*.yaml) e o mapeamento (mapeamento.yaml)
"""
from __future__ import annotations

import copy
import sys
from functools import lru_cache
from pathlib import Path

import yaml

PKG_CONFIG = Path(__file__).resolve().parent / "config"
FILES = ("signals", "thermal", "leitura", "graficos")
DEFAULT_USER_DIR = Path.home() / ".painel_ensaios"
_USER_DIR: Path | None = None


def set_user_dir(path) -> None:
    """Define a pasta de configuração do usuário (onde o app salva perfis e mapeamento)."""
    global _USER_DIR
    _USER_DIR = Path(path) if path else None
    reload()


def user_dir(create: bool = False) -> Path:
    d = _USER_DIR or DEFAULT_USER_DIR
    if create:
        d.mkdir(parents=True, exist_ok=True)
    return d


def _user_dirs() -> list[Path]:
    dirs = [DEFAULT_USER_DIR]
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable).resolve()
        dirs.append(exe.parent / "painel_config")
        # .app no macOS: Contents/MacOS/<exe> -> pasta que contém o .app
        if exe.parent.name == "MacOS":
            dirs.append(exe.parents[3] / "painel_config")
    dirs.append(Path.cwd() / "painel_config")
    if _USER_DIR is not None:
        dirs.append(_USER_DIR)
    out = []
    for d in dirs:
        if d not in out:
            out.append(d)
    return out


def search_dirs() -> list[Path]:
    """Pastas de configuração do usuário, da menor para a maior prioridade."""
    return _user_dirs()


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


def read_yaml(path) -> dict:
    with open(path, encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def write_yaml(path, data: dict, header: str = "") -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    txt = yaml.safe_dump(data, allow_unicode=True, sort_keys=False, default_flow_style=None, width=110)
    with open(path, "w", encoding="utf-8") as fh:
        if header:
            fh.write("".join(f"# {ln}\n" if ln else "#\n" for ln in header.splitlines()))
        fh.write(txt)


_RELOAD_HOOKS: list = []


def on_reload(fn):
    _RELOAD_HOOKS.append(fn)
    return fn


def reload() -> None:
    load.cache_clear()
    for fn in _RELOAD_HOOKS:
        fn()
