"""Expressões seguras para as regras criadas no app.

Exemplos::

    duty_pct > 10 e flow_lpm > 0.3
    abs(T_cp_out - T_cp_in) < 0.3
    derivada(media_movel(T_heater_out, 60)) > 0.01
    T_cell_max - T_cp_in

Só são aceitos: números, nomes de sinais, operadores (+ − × ÷ **, comparações,
e/ou/não) e as funções da tabela FUNCOES. Nada de import, atributos ou
chamadas arbitrárias: o texto vem de arquivos que podem ser compartilhados.
"""
from __future__ import annotations

import ast
import re

import numpy as np
import pandas as pd

from . import schema


class ExprError(ValueError):
    """Expressão inválida (erro de sintaxe ou função desconhecida)."""


class MissingSignal(KeyError):
    """A expressão usa um sinal que o ensaio não tem."""


# ------------------------------------------------------------------ funções
def _win(t, s):
    dt = float(np.nanmedian(np.diff(t))) if len(t) > 2 else 1.0
    return max(1, int(round(float(s) / max(dt, 1e-9))))


def _series(x, n):
    return pd.Series(np.broadcast_to(np.asarray(x, float), (n,)).copy())


class _Env:
    def __init__(self, t: np.ndarray):
        self.t = t
        self.n = len(t)

    def media_movel(self, x, s):
        n = _win(self.t, s)
        return _series(x, self.n).rolling(n, center=True, min_periods=max(1, n // 3)).mean().to_numpy()

    def derivada(self, x, s=0):
        x = np.asarray(_series(x, self.n))
        if s:
            x = self.media_movel(x, s)
        return np.gradient(x, self.t) if self.n > 2 else np.zeros(self.n)

    def atraso(self, x, s):
        k = _win(self.t, s)
        v = _series(x, self.n).shift(k).to_numpy()
        return v

    def variacao(self, x, s):
        return np.asarray(_series(x, self.n)) - self.atraso(x, s)

    @staticmethod
    def entre(x, a, b):
        x = np.asarray(x, float)
        return (x >= a) & (x <= b)

    @staticmethod
    def maximo(*a):
        return np.fmax.reduce(np.broadcast_arrays(*[np.asarray(v, float) for v in a]))

    @staticmethod
    def minimo(*a):
        return np.fmin.reduce(np.broadcast_arrays(*[np.asarray(v, float) for v in a]))

    @staticmethod
    def media(x):
        return float(np.nanmean(x))

    @staticmethod
    def mediana(x):
        return float(np.nanmedian(x))

    @staticmethod
    def desvio(x):
        return float(np.nanstd(x))


FUNCOES = {
    "abs": ("abs(x)", "valor absoluto"),
    "media_movel": ("media_movel(x, s)", "média móvel centrada numa janela de s segundos"),
    "derivada": ("derivada(x) ou derivada(x, s)", "taxa de variação por segundo (com média móvel de s segundos)"),
    "atraso": ("atraso(x, s)", "valor de x s segundos antes"),
    "variacao": ("variacao(x, s)", "x − atraso(x, s): quanto x mudou nos últimos s segundos"),
    "entre": ("entre(x, a, b)", "verdadeiro quando a ≤ x ≤ b"),
    "maximo": ("maximo(a, b, …)", "máximo ponto a ponto"),
    "minimo": ("minimo(a, b, …)", "mínimo ponto a ponto"),
    "media": ("media(x)", "média do ensaio inteiro (um número)"),
    "mediana": ("mediana(x)", "mediana do ensaio inteiro (um número)"),
    "desvio": ("desvio(x)", "desvio-padrão do ensaio inteiro (um número)"),
}

VARIAVEIS_EXTRA = {
    "t": "tempo desde o início [s]",
    "t_min": "tempo desde o início [min]",
    "T_cell_max / T_cell_min / T_cell_mean": "máxima, mínima e média das células",
    "Q_<elemento>": "calor ganho pelo fluido no elemento [W] (ex. Q_heater, Q_cold_plate)",
    "P_aquecedor_esperada": "duty × potência nominal do aquecedor [W]",
    "TA, TF, CF, CT, C, D": "valores tirados do nome do ensaio (ex. TA30 → 30)",
}

_WORDS = [(r"\bnão\b|\bnao\b", " not "), (r"\be\b", " and "), (r"\bou\b", " or ")]
_ALLOWED = (ast.Expression, ast.BoolOp, ast.BinOp, ast.UnaryOp, ast.Compare, ast.Call, ast.Name, ast.Load,
            ast.Constant, ast.And, ast.Or, ast.Not, ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.Mod,
            ast.USub, ast.UAdd, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.Eq, ast.NotEq)


def _prep(text: str) -> str:
    s = str(text).strip().replace("×", "*").replace("÷", "/").replace("−", "-").replace("≤", "<=").replace("≥", ">=")
    s = s.replace("≠", "!=")
    for pat, rep in _WORDS:
        s = re.sub(pat, rep, s)
    return s.strip()


def parse(text: str) -> ast.Expression:
    if not str(text).strip():
        raise ExprError("expressão vazia")
    try:
        tree = ast.parse(_prep(text), mode="eval")
    except SyntaxError as ex:
        raise ExprError(f"erro de sintaxe: {ex.msg}") from None
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED):
            raise ExprError(f"elemento não permitido: {type(node).__name__}")
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in FUNCOES:
                nome = getattr(node.func, "id", "?")
                raise ExprError(f"função desconhecida: {nome}. Disponíveis: {', '.join(FUNCOES)}")
            if node.keywords:
                raise ExprError("use argumentos sem nome, ex. media_movel(x, 60)")
        if isinstance(node, ast.Constant) and not isinstance(node.value, (int, float, bool)):
            raise ExprError("só números são aceitos como constantes")
    return tree


def names(text: str) -> set[str]:
    tree = parse(text)
    funcs = {n.func.id for n in ast.walk(tree) if isinstance(n, ast.Call)}
    return {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} - funcs


class Evaluator:
    """Avalia expressões sobre um ensaio (sinais + elementos de calor)."""

    def __init__(self, e, elements: dict | None = None, thermal_cfg: dict | None = None):
        self.e = e
        self.elements = elements or {}
        self.thermal = thermal_cfg or {}
        self.t = e.df["t_s"].to_numpy(dtype=float)
        self.env = _Env(self.t)
        self._cache: dict[str, object] = {}

    def value(self, name: str):
        if name in self._cache:
            return self._cache[name]
        df = self.e.df
        v = None
        if name == "t":
            v = self.t
        elif name == "t_min":
            v = self.t / 60.0
        elif name in df.columns and name != "t_s":
            v = df[name].to_numpy(dtype=float)
            if not np.isfinite(v).any():
                raise MissingSignal(name)
        elif name in ("T_cell_max", "T_cell_min", "T_cell_mean"):
            cells = schema.cell_columns(df)
            if not cells:
                raise MissingSignal(name)
            arr = df[cells].to_numpy(dtype=float)
            fn = {"T_cell_max": np.nanmax, "T_cell_min": np.nanmin, "T_cell_mean": np.nanmean}[name]
            with np.errstate(all="ignore"):
                import warnings
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    v = fn(arr, axis=1)
        elif name.startswith("Q_") and name[2:] in self.elements:
            v = self.elements[name[2:]].Q.to_numpy(dtype=float)
        elif name == "P_aquecedor_esperada":
            if "duty_pct" not in df:
                raise MissingSignal(name)
            pnom = float((self.thermal.get("heater") or {}).get("nominal_W", 1000))
            v = df["duty_pct"].clip(0, 100).to_numpy(dtype=float) / 100.0 * pnom
        elif name in ("TA", "TF", "CF", "CT", "C", "D", "B", "VF"):
            raw = self.e.meta.get(name)
            try:
                v = float(raw)
            except (TypeError, ValueError):
                raise MissingSignal(f"{name} (no nome do ensaio)") from None
        else:
            raise MissingSignal(name)
        self._cache[name] = v
        return v

    def eval(self, text: str):
        tree = parse(text)
        with np.errstate(all="ignore"):
            return self._ev(tree.body)

    def eval_bool(self, text: str) -> np.ndarray:
        v = self.eval(text)
        arr = np.broadcast_to(np.asarray(v), (len(self.t),))
        if arr.dtype != bool:
            arr = np.nan_to_num(arr.astype(float), nan=0.0) != 0
        return arr.copy()

    def eval_num(self, text: str) -> np.ndarray:
        v = self.eval(text)
        return np.broadcast_to(np.asarray(v, float), (len(self.t),)).copy()

    # --- interpretador
    def _ev(self, n):
        if isinstance(n, ast.Constant):
            return float(n.value) if not isinstance(n.value, bool) else n.value
        if isinstance(n, ast.Name):
            return self.value(n.id)
        if isinstance(n, ast.UnaryOp):
            v = self._ev(n.operand)
            if isinstance(n.op, ast.Not):
                return ~_as_bool(v)
            return -np.asarray(v, float) if isinstance(n.op, ast.USub) else v
        if isinstance(n, ast.BinOp):
            a, b = np.asarray(self._ev(n.left), float), np.asarray(self._ev(n.right), float)
            op = type(n.op)
            return {ast.Add: np.add, ast.Sub: np.subtract, ast.Mult: np.multiply, ast.Div: np.divide,
                    ast.Pow: np.power, ast.Mod: np.mod}[op](a, b)
        if isinstance(n, ast.BoolOp):
            vals = [_as_bool(self._ev(v)) for v in n.values]
            out = vals[0]
            for v in vals[1:]:
                out = (out & v) if isinstance(n.op, ast.And) else (out | v)
            return out
        if isinstance(n, ast.Compare):
            left = np.asarray(self._ev(n.left), float)
            res = None
            for op, comp in zip(n.ops, n.comparators):
                right = np.asarray(self._ev(comp), float)
                r = {ast.Lt: np.less, ast.LtE: np.less_equal, ast.Gt: np.greater, ast.GtE: np.greater_equal,
                     ast.Eq: np.equal, ast.NotEq: np.not_equal}[type(op)](left, right)
                res = r if res is None else (res & r)
                left = right
            return res
        if isinstance(n, ast.Call):
            args = [self._ev(a) for a in n.args]
            fn = n.func.id
            if fn == "abs":
                return np.abs(np.asarray(args[0], float))
            try:
                return getattr(self.env, fn)(*args)
            except TypeError as ex:
                raise ExprError(f"{fn}: argumentos errados ({FUNCOES[fn][0]})") from ex
        raise ExprError(f"elemento não suportado: {type(n).__name__}")


def _as_bool(v):
    a = np.asarray(v)
    if a.dtype == bool:
        return a
    return np.nan_to_num(a.astype(float), nan=0.0) != 0
