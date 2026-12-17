"""Expressões seguras usadas nas regras, variáveis e parâmetros dos perfis.

Exemplos::

    duty_pct > duty_min_pct and flow_lpm > vazao_min_lpm
    abs(T_cp_out - T_cp_in) < 0.3
    derivada(media_movel(T_heater_out, 60)) > 0.01
    mediana(x - mediana_de("T_cell_*"))     # x = sinal atual numa regra "para cada"

Só são aceitos: números, nomes (sinais, parâmetros, variáveis do perfil),
operadores (+ − × ÷ **, comparações, e/ou/não) e as funções de FUNCOES.
Nada de import, atributos ou chamadas arbitrárias: o texto vem de arquivos
que podem ser compartilhados.

Funções que resumem (media, mediana, maior, ...) devolvem UM número. Quando a
regra define um trecho (ex. tipo "trechos" ou "ensaio" com "quando"), elas só
olham as amostras desse trecho.
"""
from __future__ import annotations

import ast
import fnmatch
import re
import warnings

import numpy as np
import pandas as pd

from . import schema


class ExprError(ValueError):
    """Expressão inválida (erro de sintaxe ou função desconhecida)."""


class MissingSignal(KeyError):
    """A expressão usa um sinal que o ensaio não tem."""


# nome: (assinatura, descrição) — usado na validação, nos tooltips e na Ajuda
FUNCOES = {
    "abs": ("abs(x)", "absolute value, point by point"),
    "media_movel": ("media_movel(x, s)", "centred moving average over a window of s seconds"),
    "derivada": ("derivada(x) or derivada(x, s)", "rate of change per second (with a moving average of s seconds)"),
    "taxa": ("taxa(x)", "change per second between neighbouring samples, unsmoothed (good for finding jumps)"),
    "atraso": ("atraso(x, s)", "value of x s seconds earlier"),
    "variacao": ("variacao(x, s)", "x − atraso(x, s): how much x changed in the last s seconds"),
    "desvio_movel": ("desvio_movel(x, s)", "standard deviation over a moving window of s seconds"),
    "amplitude_movel": ("amplitude_movel(x, s)", "maximum − minimum over a moving window of s seconds (ending at the point)"),
    "entre": ("entre(x, a, b)", "true when a ≤ x ≤ b"),
    "se": ("se(cond, a, b)", "a where cond is true, otherwise b"),
    "maximo": ("maximo(a, b, …)", "point-by-point maximum of the arguments (any expressions)"),
    "minimo": ("minimo(a, b, …)", "point-by-point minimum of the arguments (any expressions)"),
    "mediana_de": ("mediana_de(a, b, …)", "median across several signals, at each instant. Accepts patterns in "
                   "quotes, e.g. mediana_de(\"T_cell_*\"). Signals the test does not have are ignored"),
    "media_de": ("media_de(a, b, …)", "mean across several signals, at each instant (accepts \"pattern*\")"),
    "maximo_de": ("maximo_de(a, b, …)", "maximum across several signals, at each instant (accepts \"pattern*\")"),
    "minimo_de": ("minimo_de(a, b, …)", "minimum across several signals, at each instant (accepts \"pattern*\")"),
    "quantil_de": ("quantil_de(q, a, b, …)", "quantile q (0 to 1) across several signals, at each instant, e.g. "
                   "quantil_de(0.9, \"T_cell_*\")"),
    "existentes": ("existentes(a, b, …)", "how many of the signals the test has (accepts \"pattern*\")"),
    "existe": ("existe(sinal)", "1 if the test has the signal, 0 if not"),
    "se_existir": ("se_existir(a, b)", "a if the test has a; otherwise b"),
    "sentinelas": ("sentinelas(sinal)", "how many samples of the signal were a sentinel value (e.g. 9.9e37) and were discarded"),
    # resumos (um número; respeitam o trecho da regra)
    "media": ("media(x)", "mean (a number)"),
    "mediana": ("mediana(x)", "median (a number)"),
    "desvio": ("desvio(x)", "standard deviation (a number)"),
    "maior": ("maior(x)", "largest value (a number)"),
    "menor": ("menor(x)", "smallest value (a number)"),
    "amplitude": ("amplitude(x)", "largest − smallest (a number)"),
    "quantil": ("quantil(x, q)", "quantile q between 0 and 1 (a number)"),
    "inicio": ("inicio(x) or inicio(x, f)", "mean of the first fraction f of the samples (default 0.1)"),
    "final": ("final(x) or final(x, f)", "mean of the last fraction f of the samples (default 0.1)"),
    "frac": ("frac(cond)", "fraction of the samples where cond is true (0 to 1)"),
    "conta": ("conta(cond)", "number of samples where cond is true"),
}

# funções cujos argumentos são NOMES (não valores)
_NAME_FUNCS = {"existe", "existentes", "sentinelas"}
# funções que toleram sinais ausentes nos argumentos
_LENIENT = {"mediana_de", "media_de", "maximo_de", "minimo_de", "quantil_de", "se_existir"}
_PATTERN_FUNCS = {"mediana_de", "media_de", "maximo_de", "minimo_de", "quantil_de", "existentes"}

VARIAVEIS_EXTRA = {
    "x": "the current signal, in a rule with “for each signal”",
    "t / t_min": "time since the start [s] / [min]",
    "dt": "interval to the next sample [s]",
    "duracao_ensaio": "test duration [s]",
    "n_amostras / n_celulas": "number of samples / of cell sensors (T_cell_*) with data",
    "com_bateria": "1 if the test has cell columns (T_cell_…) with data, 0 if not",
    "<parameter>": "any profile parameter (e.g. vazao_min_lpm)",
    "<variable>": "any profile variable (named expression)",
}

# Lógica no estilo Python (and, or, not). Também aceitos: !, &&, || e, por compatibilidade
# com perfis antigos, as palavras e / ou / não.
_WORDS = [(r"&&", " and "), (r"\|\|", " or "), (r"!(?!=)", " not "),
          (r"\bnão\b|\bnao\b", " not "), (r"\be\b", " and "), (r"\bou\b", " or "),
          (r"\bverdadeiro\b", " True "), (r"\bfalso\b", " False ")]
OPERADORES = [
    ("+  -  *  /  **  %", "arithmetic (** = power, % = remainder)"),
    ("<  <=  >  >=  ==  !=", "comparisons (point by point); also ≤ ≥ ≠"),
    ("and   (or &&)", "logical and: a and b"),
    ("or    (or ||)", "logical or: a or b"),
    ("not   (or !)", "negation: not a, !a, not (a and b)"),
    ("True / False", "true / false"),
    ("( )", "groups: not (a or b) and c"),
]
_ALLOWED = (ast.Expression, ast.BoolOp, ast.BinOp, ast.UnaryOp, ast.Compare, ast.Call, ast.Name, ast.Load,
            ast.Constant, ast.And, ast.Or, ast.Not, ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.Mod,
            ast.USub, ast.UAdd, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.Eq, ast.NotEq)


_STR = re.compile(r"(\"[^\"]*\"|'[^']*')")
_PT_WORDS = [(r"\bnão\b|\bnao\b", "not"), (r"\be\b", "and"), (r"\bou\b", "or"),
             (r"\bverdadeiro\b", "True"), (r"\bfalso\b", "False")]


def to_python(text):
    """Reescreve e / ou / não (perfis antigos) como and / or / not, fora de textos entre aspas.
    Devolve o valor sem mudança se não for texto."""
    if not isinstance(text, str):
        return text
    partes = _STR.split(text)
    for i in range(0, len(partes), 2):
        for pat, rep in _PT_WORDS:
            partes[i] = re.sub(pat, rep, partes[i])
    return "".join(partes)


def _prep(text: str) -> str:
    s = str(text).strip().replace("×", "*").replace("÷", "/").replace("−", "-").replace("≤", "<=")
    s = s.replace("≥", ">=").replace("≠", "!=")
    for pat, rep in _WORDS:
        s = re.sub(pat, rep, s)
    return s.strip()


def parse(text) -> ast.Expression:
    if isinstance(text, bool):
        text = str(int(text))
    if not str(text).strip():
        raise ExprError("empty expression")
    try:
        tree = ast.parse(_prep(str(text)), mode="eval")
    except SyntaxError as ex:
        raise ExprError(f"syntax error: {ex.msg}") from None
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED):
            raise ExprError(f"element not allowed: {type(node).__name__}")
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in FUNCOES:
                nome = getattr(node.func, "id", "?")
                raise ExprError(f"unknown function: {nome}")
            if node.keywords:
                raise ExprError("use unnamed arguments, e.g. media_movel(x, 60)")
            if node.func.id in _NAME_FUNCS and not all(
                    isinstance(a, ast.Name) or (isinstance(a, ast.Constant) and isinstance(a.value, str)
                                                and node.func.id in _PATTERN_FUNCS) for a in node.args):
                raise ExprError(f"{node.func.id}: the arguments are names of signals/elements")
    textos = {id(a) for n in ast.walk(tree) if isinstance(n, ast.Call) and n.func.id in _PATTERN_FUNCS
              for a in n.args if isinstance(a, ast.Constant) and isinstance(a.value, str)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and not isinstance(node.value, (int, float, bool)) and id(node) not in textos:
            raise ExprError("only numbers are accepted as constants (text only as a signal pattern in "
                            "mediana_de, maximo_de… e.g. \"T_cell_*\")")
    return tree


def names(text) -> set[str]:
    tree = parse(text)
    funcs = {n.func.id for n in ast.walk(tree) if isinstance(n, ast.Call)}
    return {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} - funcs


def _win(t, s):
    dt = float(np.nanmedian(np.diff(t))) if len(t) > 2 else 1.0
    return max(1, int(round(float(s) / max(dt, 1e-9))))


def _as_bool(v):
    a = np.asarray(v)
    if a.dtype == bool:
        return a
    return np.nan_to_num(a.astype(float), nan=0.0) != 0


class Evaluator:
    """Avalia expressões sobre um ensaio.

    params: parâmetros do perfil (números); variables: expressões com nome;
    mask: trecho para as funções de resumo.
    """

    def __init__(self, e, params: dict | None = None, variables: dict | None = None):
        self.e = e
        self.params = params or {}
        self.variables = variables or {}
        self.t = e.df["t_s"].to_numpy(dtype=float)
        self.n = len(self.t)
        self.mask: np.ndarray | None = None
        self.current: str | None = None
        self._cache: dict[str, object] = {}
        self._stack: list[str] = []

    # ------------------------------------------------------------------ contexto
    def _clone(self) -> "Evaluator":
        ev = Evaluator.__new__(Evaluator)
        ev.__dict__.update(self.__dict__)
        ev._stack = []
        return ev

    def with_current(self, sig: str | None) -> "Evaluator":
        ev = self._clone()
        ev.current = sig
        # sinais e variáveis sem trecho continuam valendo; o que depende de x não
        ev._cache = {k: v for k, v in self._cache.items() if not k.startswith("@")}
        ev._cache = {k: v for k, v in ev._cache.items() if k not in self.variables}
        return ev

    def with_mask(self, mask) -> "Evaluator":
        ev = self._clone()
        ev.mask = None if mask is None else np.asarray(mask, bool)
        # resumos dentro de variáveis dependem do trecho
        ev._cache = {k: v for k, v in self._cache.items() if k not in self.variables and not k.startswith("@")}
        return ev

    def has(self, name: str) -> bool:
        try:
            v = self.value(name)
        except (MissingSignal, ExprError):
            return False
        return bool(np.isfinite(np.asarray(v, float)).any())

    # ------------------------------------------------------------------ nomes
    def value(self, name: str):
        key = name if name != "x" else f"@x:{self.current}"
        if key in self._cache:
            return self._cache[key]
        v = self._value(name)
        self._cache[key] = v
        return v

    def _value(self, name: str):
        df = self.e.df
        if name == "x":
            if self.current is None:
                raise ExprError("'x' can only be used in rules with 'for each signal'")
            return self.value(self.current)
        if name in self.variables:
            if name in self._stack:
                raise ExprError(f"variable '{name}' depends on itself")
            self._stack.append(name)
            try:
                return self.eval(self.variables[name])
            finally:
                self._stack.pop()
        if name in self.params:
            v = self.params[name]
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                return float(v)
            return self.eval(str(v))
        if name == "t":
            return self.t
        if name == "t_min":
            return self.t / 60.0
        if name == "dt":
            d = np.diff(self.t)
            return np.concatenate([d, [np.nan]]) if self.n else np.array([])
        if name == "duracao_ensaio":
            return float(self.t[-1] - self.t[0]) if self.n else 0.0
        if name == "n_amostras":
            return float(self.n)
        if name == "n_celulas":
            return float(len([c for c in schema.cell_columns(df) if df[c].notna().any()]))
        if name == "com_bateria":
            return float(self.value("n_celulas") > 0)
        if name in df.columns and name != "t_s":
            v = df[name].to_numpy(dtype=float)
            if not np.isfinite(v).any():
                raise MissingSignal(name)
            return v
        raise MissingSignal(name)

    # ------------------------------------------------------------------ avaliação
    def eval(self, text):
        if isinstance(text, (int, float)) and not isinstance(text, bool):
            return float(text)
        tree = parse(text)
        with np.errstate(all="ignore"), warnings.catch_warnings():
            warnings.simplefilter("ignore")
            return self._ev(tree.body)

    def eval_bool(self, text) -> np.ndarray:
        v = self.eval(text)
        arr = np.broadcast_to(np.asarray(v), (self.n,))
        if arr.dtype != bool:
            arr = np.nan_to_num(arr.astype(float), nan=0.0) != 0
        return arr.copy()

    def eval_num(self, text) -> np.ndarray:
        v = self.eval(text)
        return np.broadcast_to(np.asarray(v, float), (self.n,)).copy()

    def eval_scalar(self, text) -> float:
        v = np.asarray(self.eval(text))
        if v.ndim == 0:
            return float(v) if v.dtype != bool else float(bool(v))
        raise ExprError(f"'{text}' returns a series; use media(), maior(), frac()… to get a number")

    def _sel(self, x):
        a = np.broadcast_to(np.asarray(x, float), (self.n,))
        if self.mask is not None:
            a = a[self.mask]
        return a[np.isfinite(a)]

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
            return {ast.Add: np.add, ast.Sub: np.subtract, ast.Mult: np.multiply, ast.Div: np.divide,
                    ast.Pow: np.power, ast.Mod: np.mod}[type(n.op)](a, b)
        if isinstance(n, ast.BoolOp):
            # curto-circuito para escalares: "existe(a) e media(a) > 1" não avalia a se não existe
            out = None
            for v in n.values:
                val = _as_bool(self._ev(v))
                out = val if out is None else ((out & val) if isinstance(n.op, ast.And) else (out | val))
                if np.ndim(out) == 0 and ((isinstance(n.op, ast.And) and not out)
                                          or (isinstance(n.op, ast.Or) and out)):
                    return out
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
            return self._call(n.func.id, n.args)
        raise ExprError(f"unsupported element: {type(n).__name__}")

    def _expand_args(self, nodes) -> list:
        """Argumentos de texto ("T_cell_*") viram os sinais do ensaio que casam com o padrão."""
        out = []
        cols = [c for c in self.e.df.columns if c != "t_s"]
        for a in nodes:
            if isinstance(a, ast.Constant) and isinstance(a.value, str):
                hits = sorted(c for c in cols if fnmatch.fnmatchcase(c, a.value) and self.e.df[c].notna().any())
                if not hits:
                    raise MissingSignal(f"no signal matches \"{a.value}\"")
                out += hits
            else:
                out.append(a)
        return out

    def _arg_name(self, a) -> str:
        return self.current if (a.id == "x" and self.current) else a.id

    def _call(self, fn, nodes):
        if fn in _NAME_FUNCS:
            nms = [self._arg_name(a) if isinstance(a, ast.Name) else a.value for a in nodes]
            if fn == "existe":
                return float(self.has(nms[0]))
            if fn == "existentes":
                return float(sum(self.has(x) for x in self._expand_args(nodes)))
            if fn == "sentinelas":
                return float(self.e.sentinels.get(nms[0], 0))
        if fn in _LENIENT:
            vals = []
            q = None
            if fn == "quantil_de":
                if not nodes:
                    raise ExprError("quantil_de(q, a, b, …)")
                q = float(self._ev(nodes[0]))
                nodes = nodes[1:]
            nodes = [ast.Name(id=n, ctx=ast.Load()) if isinstance(n, str) else n for n in self._expand_args(nodes)]
            for a in nodes:
                try:
                    v = self._ev(a)
                except MissingSignal:
                    continue
                if fn == "se_existir":
                    return v
                vals.append(v)
            if not vals:
                raise MissingSignal("none of the signals of " + fn)
            arr = np.vstack([np.broadcast_to(np.asarray(v, float), (self.n,)) for v in vals])
            with np.errstate(all="ignore"), warnings.catch_warnings():
                warnings.simplefilter("ignore", RuntimeWarning)
                if fn == "quantil_de":
                    return np.nanquantile(arr, q, axis=0)
                return {"mediana_de": np.nanmedian, "media_de": np.nanmean, "maximo_de": np.nanmax,
                        "minimo_de": np.nanmin}[fn](arr, axis=0)
        args = [self._ev(a) for a in nodes]
        try:
            return getattr(self, f"_f_{fn}")(*args)
        except TypeError as ex:
            raise ExprError(f"{fn}: wrong arguments ({FUNCOES[fn][0]})") from ex

    # ------------------------------------------------------------------ funções ponto a ponto
    def _s(self, x):
        return pd.Series(np.broadcast_to(np.asarray(x, float), (self.n,)).copy())

    def _f_abs(self, x):
        return np.abs(np.asarray(x, float))

    def _f_media_movel(self, x, s):
        k = _win(self.t, s)
        return self._s(x).rolling(k, center=True, min_periods=max(1, k // 3)).mean().to_numpy()

    def _f_derivada(self, x, s=0):
        x = self._s(x).to_numpy()
        if s:
            x = self._f_media_movel(x, s)
        return np.gradient(x, self.t) if self.n > 2 else np.zeros(self.n)

    def _f_taxa(self, x):
        v = self._s(x).to_numpy()
        out = np.full(self.n, np.nan)
        if self.n > 1:
            out[1:] = np.diff(v) / np.diff(self.t)
        return out

    def _f_atraso(self, x, s):
        return self._s(x).shift(_win(self.t, s)).to_numpy()

    def _f_variacao(self, x, s):
        return self._s(x).to_numpy() - self._f_atraso(x, s)

    def _f_desvio_movel(self, x, s):
        k = _win(self.t, s)
        return self._s(x).rolling(k, center=True, min_periods=max(2, k // 3)).std().to_numpy()

    def _f_amplitude_movel(self, x, s):
        k = _win(self.t, s)
        r = self._s(x).rolling(k, min_periods=k)
        return (r.max() - r.min()).to_numpy()

    @staticmethod
    def _f_entre(x, a, b):
        x = np.asarray(x, float)
        return (x >= a) & (x <= b)

    @staticmethod
    def _f_se(c, a, b):
        return np.where(_as_bool(c), a, b)

    @staticmethod
    def _f_maximo(*a):
        return np.fmax.reduce(np.broadcast_arrays(*[np.asarray(v, float) for v in a]))

    @staticmethod
    def _f_minimo(*a):
        return np.fmin.reduce(np.broadcast_arrays(*[np.asarray(v, float) for v in a]))

    def _f_media(self, x):
        v = self._sel(x)
        return float(np.mean(v)) if len(v) else np.nan

    def _f_mediana(self, x):
        v = self._sel(x)
        return float(np.median(v)) if len(v) else np.nan

    def _f_desvio(self, x):
        v = self._sel(x)
        return float(np.std(v)) if len(v) else np.nan

    def _f_maior(self, x):
        v = self._sel(x)
        return float(np.max(v)) if len(v) else np.nan

    def _f_menor(self, x):
        v = self._sel(x)
        return float(np.min(v)) if len(v) else np.nan

    def _f_amplitude(self, x):
        v = self._sel(x)
        return float(np.max(v) - np.min(v)) if len(v) else np.nan

    def _f_quantil(self, x, q):
        v = self._sel(x)
        return float(np.quantile(v, float(q))) if len(v) else np.nan

    def _f_inicio(self, x, f=0.1):
        v = self._sel(x)
        k = max(2, int(len(v) * float(f)))
        return float(np.mean(v[:k])) if len(v) else np.nan

    def _f_final(self, x, f=0.1):
        v = self._sel(x)
        k = max(2, int(len(v) * float(f)))
        return float(np.mean(v[-k:])) if len(v) else np.nan

    def _f_frac(self, c):
        b = np.broadcast_to(_as_bool(c), (self.n,))
        if self.mask is not None:
            b = b[self.mask]
        return float(b.mean()) if len(b) else np.nan

    def _f_conta(self, c):
        b = np.broadcast_to(_as_bool(c), (self.n,))
        if self.mask is not None:
            b = b[self.mask]
        return float(b.sum())


_FMT = re.compile(r"\{([^{}:]+)(?::([^{}]+))?\}")


def render(text: str, ev: Evaluator, extra: dict | None = None) -> str:
    """Troca {expressão} e {expressão:.1f} pelo valor calculado (no trecho do evaluator)."""
    extra = extra or {}

    def rep(m):
        expr_txt, fmt = m.group(1).strip(), m.group(2)
        if expr_txt in extra:
            return str(extra[expr_txt])
        try:
            v = np.asarray(ev.eval(expr_txt))
            if v.ndim:
                return m.group(0)
            v = float(v)
            return format(v, fmt) if fmt else f"{v:.3g}"
        except Exception:  # noqa: BLE001 - texto de mensagem não pode derrubar a regra
            return m.group(0)

    return _FMT.sub(rep, str(text or ""))
