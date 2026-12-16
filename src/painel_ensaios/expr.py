"""Expressões seguras usadas nas regras, variáveis e parâmetros dos perfis.

Exemplos::

    duty_pct > duty_min_pct e flow_lpm > vazao_min_lpm
    abs(T_cp_out - T_cp_in) < 0.3
    derivada(media_movel(T_heater_out, 60)) > 0.01
    mediana(x - mediana_celulas())          # x = sinal atual numa regra "para cada"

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
import re
import warnings

import numpy as np
import pandas as pd

from . import heat, schema


class ExprError(ValueError):
    """Expressão inválida (erro de sintaxe ou função desconhecida)."""


class MissingSignal(KeyError):
    """A expressão usa um sinal que o ensaio não tem."""


# nome: (assinatura, descrição) — usado na validação, nos tooltips e na Ajuda
FUNCOES = {
    "abs": ("abs(x)", "valor absoluto, ponto a ponto"),
    "media_movel": ("media_movel(x, s)", "média móvel centrada numa janela de s segundos"),
    "derivada": ("derivada(x) ou derivada(x, s)", "taxa de variação por segundo (com média móvel de s segundos)"),
    "taxa": ("taxa(x)", "variação por segundo entre amostras vizinhas, sem suavizar (bom para achar saltos)"),
    "atraso": ("atraso(x, s)", "valor de x s segundos antes"),
    "variacao": ("variacao(x, s)", "x − atraso(x, s): quanto x mudou nos últimos s segundos"),
    "desvio_movel": ("desvio_movel(x, s)", "desvio-padrão numa janela móvel de s segundos"),
    "amplitude_movel": ("amplitude_movel(x, s)", "máximo − mínimo numa janela móvel de s segundos (que termina no ponto)"),
    "entre": ("entre(x, a, b)", "verdadeiro quando a ≤ x ≤ b"),
    "se": ("se(cond, a, b)", "a onde cond é verdadeira, senão b"),
    "maximo": ("maximo(a, b, …)", "máximo ponto a ponto entre os argumentos"),
    "minimo": ("minimo(a, b, …)", "mínimo ponto a ponto entre os argumentos"),
    "capacidade": ("capacidade(vazao_lpm, T)", "ṁ·cp do fluido [W/K] para a vazão (L/min) e a temperatura (°C)"),
    "mediana_celulas": ("mediana_celulas() ou mediana_celulas(lim)",
                        "mediana das células a cada instante; com lim, sem as células que fogem mais de lim K"),
    "max_celulas": ("max_celulas() ou max_celulas(lim)", "maior célula a cada instante (com lim: sem as que fogem)"),
    "min_celulas": ("min_celulas() ou min_celulas(lim)", "menor célula a cada instante (com lim: sem as que fogem)"),
    "mediana_de": ("mediana_de(a, b, …)", "mediana ponto a ponto; sinais que o ensaio não tem são ignorados"),
    "maximo_de": ("maximo_de(a, b, …)", "máximo ponto a ponto; sinais ausentes são ignorados"),
    "minimo_de": ("minimo_de(a, b, …)", "mínimo ponto a ponto; sinais ausentes são ignorados"),
    "existentes": ("existentes(a, b, …)", "quantos dos sinais o ensaio tem"),
    "existe": ("existe(sinal)", "1 se o ensaio tem o sinal, 0 se não"),
    "se_existir": ("se_existir(a, b)", "a se o ensaio tem a; senão b"),
    "sentinelas": ("sentinelas(sinal)", "quantas amostras do sinal eram valor sentinela (ex. 9,9e37) e foram descartadas"),
    "residuo_pct": ("residuo_pct(balanço)", "resíduo do balanço de energia em % da energia trocada"),
    "residuo_kJ": ("residuo_kJ(balanço)", "resíduo do balanço de energia [kJ]"),
    "trocado_kJ": ("trocado_kJ(balanço)", "energia trocada no balanço [kJ] (metade da soma dos módulos)"),
    "energia_kJ": ("energia_kJ(elemento)", "energia ganha pelo fluido no elemento de calor [kJ]"),
    # resumos (um número; respeitam o trecho da regra)
    "media": ("media(x)", "média (um número)"),
    "mediana": ("mediana(x)", "mediana (um número)"),
    "desvio": ("desvio(x)", "desvio-padrão (um número)"),
    "maior": ("maior(x)", "maior valor (um número)"),
    "menor": ("menor(x)", "menor valor (um número)"),
    "amplitude": ("amplitude(x)", "maior − menor (um número)"),
    "quantil": ("quantil(x, q)", "quantil q entre 0 e 1 (um número)"),
    "inicio": ("inicio(x) ou inicio(x, f)", "média da fração inicial f das amostras (padrão 0,1)"),
    "final": ("final(x) ou final(x, f)", "média da fração final f das amostras (padrão 0,1)"),
    "frac": ("frac(cond)", "fração das amostras em que cond é verdadeira (0 a 1)"),
    "conta": ("conta(cond)", "número de amostras em que cond é verdadeira"),
}

# funções cujos argumentos são NOMES (não valores)
_NAME_FUNCS = {"existe", "existentes", "sentinelas", "residuo_pct", "residuo_kJ", "trocado_kJ", "energia_kJ"}
# funções que toleram sinais ausentes nos argumentos
_LENIENT = {"mediana_de", "maximo_de", "minimo_de", "se_existir"}

VARIAVEIS_EXTRA = {
    "x": "o sinal atual, numa regra com “para cada sinal”",
    "t / t_min": "tempo desde o início [s] / [min]",
    "dt": "intervalo até a amostra seguinte [s]",
    "duracao_ensaio": "duração do ensaio [s]",
    "n_amostras / n_celulas": "número de amostras / de sensores de célula",
    "Q_<elemento>": "calor ganho pelo fluido no elemento [W] (ex. Q_heater, Q_cold_plate)",
    "P_aquecedor_esperada": "duty × potência nominal do aquecedor [W]",
    "com_bateria": "1 se o ensaio tem bateria (B1 ou série DETEBAT), 0 se não",
    "TA, TF, CF, CT, C, D, VF": "valores tirados do nome do ensaio (ex. TA30 → 30)",
    "<parâmetro>": "qualquer parâmetro do perfil (ex. vazao_min_lpm)",
    "<variável>": "qualquer variável do perfil (expressão com nome)",
}

_WORDS = [(r"\bnão\b|\bnao\b", " not "), (r"\be\b", " and "), (r"\bou\b", " or ")]
_ALLOWED = (ast.Expression, ast.BoolOp, ast.BinOp, ast.UnaryOp, ast.Compare, ast.Call, ast.Name, ast.Load,
            ast.Constant, ast.And, ast.Or, ast.Not, ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.Mod,
            ast.USub, ast.UAdd, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.Eq, ast.NotEq)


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
        raise ExprError("expressão vazia")
    try:
        tree = ast.parse(_prep(str(text)), mode="eval")
    except SyntaxError as ex:
        raise ExprError(f"erro de sintaxe: {ex.msg}") from None
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED):
            raise ExprError(f"elemento não permitido: {type(node).__name__}")
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in FUNCOES:
                nome = getattr(node.func, "id", "?")
                raise ExprError(f"função desconhecida: {nome}")
            if node.keywords:
                raise ExprError("use argumentos sem nome, ex. media_movel(x, 60)")
            if node.func.id in _NAME_FUNCS and not all(isinstance(a, ast.Name) for a in node.args):
                raise ExprError(f"{node.func.id}: os argumentos são nomes de sinais/elementos")
        if isinstance(node, ast.Constant) and not isinstance(node.value, (int, float, bool)):
            raise ExprError("só números são aceitos como constantes")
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
    elements/balances: trocas de calor; mask: trecho para as funções de resumo.
    """

    def __init__(self, e, elements: dict | None = None, thermal_cfg: dict | None = None,
                 params: dict | None = None, variables: dict | None = None, balances: dict | None = None):
        self.e = e
        self.elements = elements or {}
        self.balances = balances or {}
        self.thermal = thermal_cfg or {}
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
                raise ExprError("'x' só pode ser usado em regras com 'para cada sinal'")
            return self.value(self.current)
        if name in self.variables:
            if name in self._stack:
                raise ExprError(f"variável '{name}' depende dela mesma")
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
            cb = self.e.meta.get("com_bateria")
            return 0.0 if cb is False else 1.0
        if name in df.columns and name != "t_s":
            v = df[name].to_numpy(dtype=float)
            if not np.isfinite(v).any():
                raise MissingSignal(name)
            return v
        if name.startswith("Q_") and name[2:] in self.elements:
            return self.elements[name[2:]].Q.to_numpy(dtype=float)
        if name == "P_aquecedor_esperada":
            if "duty_pct" not in df:
                raise MissingSignal(name)
            pnom = float((self.thermal.get("heater") or {}).get("nominal_W", 1000))
            return df["duty_pct"].clip(0, 100).to_numpy(dtype=float) / 100.0 * pnom
        if name in ("TA", "TF", "CF", "CT", "C", "D", "B", "VF") or name in self.e.meta:
            raw = self.e.meta.get(name)
            try:
                return float(raw)
            except (TypeError, ValueError):
                raise MissingSignal(f"{name} (no nome do ensaio)") from None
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
        raise ExprError(f"'{text}' devolve uma série; use media(), maior(), frac()… para ter um número")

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
        raise ExprError(f"elemento não suportado: {type(n).__name__}")

    def _arg_name(self, a) -> str:
        return self.current if (a.id == "x" and self.current) else a.id

    def _call(self, fn, nodes):
        if fn in _NAME_FUNCS:
            nms = [self._arg_name(a) for a in nodes]
            if fn == "existe":
                return float(self.has(nms[0]))
            if fn == "existentes":
                return float(sum(self.has(x) for x in nms))
            if fn == "sentinelas":
                return float(self.e.sentinels.get(nms[0], 0))
            if fn in ("residuo_pct", "residuo_kJ", "trocado_kJ"):
                b = self.balances.get(nms[0])
                if b is None:
                    raise MissingSignal(f"balanço {nms[0]}")
                return float({"residuo_pct": b.residual_pct, "residuo_kJ": b.residual_kJ,
                              "trocado_kJ": b.throughput_kJ / 2}[fn])
            if fn == "energia_kJ":
                el = self.elements.get(nms[0])
                if el is None:
                    raise MissingSignal(f"elemento {nms[0]}")
                return el.energy_kJ(self.t)
        if fn in _LENIENT:
            vals = []
            for a in nodes:
                try:
                    v = self._ev(a)
                except MissingSignal:
                    continue
                if fn == "se_existir":
                    return v
                vals.append(v)
            if not vals:
                raise MissingSignal("nenhum dos sinais de " + fn)
            arr = np.vstack([np.broadcast_to(np.asarray(v, float), (self.n,)) for v in vals])
            return {"mediana_de": np.nanmedian, "maximo_de": np.nanmax, "minimo_de": np.nanmin}[fn](arr, axis=0)
        args = [self._ev(a) for a in nodes]
        try:
            return getattr(self, f"_f_{fn}")(*args)
        except TypeError as ex:
            raise ExprError(f"{fn}: argumentos errados ({FUNCOES[fn][0]})") from ex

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

    def _f_capacidade(self, flow, T):
        return heat.capacity_rate(np.broadcast_to(np.asarray(flow, float), (self.n,)),
                                  np.broadcast_to(np.asarray(T, float), (self.n,)))

    def _cells(self, lim=None):
        df = self.e.df
        cells = [c for c in schema.cell_columns(df) if df[c].notna().any()]
        if not cells:
            raise MissingSignal("temperaturas de célula")
        sub = df[cells]
        if lim is not None:
            dev = sub.sub(sub.median(axis=1), axis=0).median()
            good = [c for c in cells if abs(dev[c]) <= float(lim)]
            sub = df[good or cells]
        return sub

    def _f_mediana_celulas(self, lim=None):
        return self._cells(lim).median(axis=1).to_numpy(dtype=float)

    def _f_max_celulas(self, lim=None):
        return self._cells(lim).max(axis=1).to_numpy(dtype=float)

    def _f_min_celulas(self, lim=None):
        return self._cells(lim).min(axis=1).to_numpy(dtype=float)

    # ------------------------------------------------------------------ resumos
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
