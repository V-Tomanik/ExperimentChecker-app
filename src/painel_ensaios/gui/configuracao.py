"""Área Configuração: leitura de arquivos, sinais, perfis, verificações (formulário + YAML) e gráficos."""
from __future__ import annotations

import copy
import html
from pathlib import Path

import yaml
from PySide6 import QtCore, QtGui, QtWidgets

from .. import checks, config, expr, profiles, rules, schema

MONO = None


def mono():
    global MONO
    if MONO is None:
        MONO = QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.FixedFont)
    return MONO


def _split(txt: str) -> list[str]:
    return [s.strip() for s in str(txt).replace(";", ",").split(",") if s.strip()]


def _num_or_text(txt: str):
    txt = txt.strip()
    if not txt:
        return None
    try:
        v = float(txt.replace(",", ".")) if txt.count(",") <= 1 and "(" not in txt else None
    except ValueError:
        v = None
    if v is None:
        return txt
    return int(v) if v.is_integer() else v


def _fmt(v) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, float):
        return f"{v:g}"
    return str(v)


def help_label(text: str) -> QtWidgets.QLabel:
    lab = QtWidgets.QLabel("ⓘ")
    lab.setToolTip(text)
    lab.setStyleSheet("color:#2a6fb0; font-weight:bold")
    lab.setCursor(QtCore.Qt.WhatsThisCursor)
    return lab


# ====================================================================== sessão
class ProfileSession(QtCore.QObject):
    """Perfil em edição, compartilhado pelas abas Perfis e Verificações."""
    changed = QtCore.Signal()          # conteúdo mudou (formulários devem se redesenhar)
    state = QtCore.Signal()            # sujo/limpo ou caminho mudou
    saved = QtCore.Signal(str)

    def __init__(self):
        super().__init__()
        self.prof: profiles.Profile | None = None
        self.dirty = False
        self.ensaio = None

    def load(self, p: profiles.Profile):
        self.prof = profiles.Profile(copy.deepcopy(p.data), p.path, p.builtin, list(p.erros))
        self.prof.data.setdefault("regras", [])
        self.dirty = False
        self.changed.emit()
        self.state.emit()

    def touch(self, redraw=False):
        self.dirty = True
        if redraw:
            self.changed.emit()
        self.state.emit()

    def evaluator(self):
        ctx = checks.make_context(self.ensaio, self.prof)
        return ctx, checks.evaluator(ctx, self.prof)


class ProfileBar(QtWidgets.QWidget):
    """Escolha do perfil em edição + salvar/duplicar/importar/exportar/excluir."""

    def __init__(self, session: ProfileSession, parent=None):
        super().__init__(parent)
        self.s = session
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(QtWidgets.QLabel("<b>Perfil em edição:</b>"))
        self.cmb = QtWidgets.QComboBox()
        self.cmb.setMinimumWidth(240)
        self.cmb.setToolTip("Perfil mostrado nas abas Perfis e Verificações")
        self.cmb.activated.connect(self._on_pick)
        row.addWidget(self.cmb)
        for txt, fn, tip in (
                ("💾 Salvar", self.save, "Grava o perfil na pasta de configuração (perfis/<nome>.yaml)"),
                ("Duplicar…", self.duplicate, "Cria um perfil novo a partir deste"),
                ("Novo vazio…", self.new_empty, "Cria um perfil sem regras"),
                ("Abrir YAML…", self.import_profile, "Importa um arquivo de perfil (.yaml) de outra pessoa"),
                ("Salvar como YAML…", self.export_profile, "Exporta este perfil para um arquivo .yaml"),
                ("Excluir", self.delete_profile, "Apaga o arquivo do perfil da pasta de configuração")):
            b = QtWidgets.QPushButton(txt)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        self.lbl = QtWidgets.QLabel()
        self.lbl.setWordWrap(True)
        self.lbl.setStyleSheet("color:#555")
        lay.addWidget(self.lbl)
        self.s.state.connect(self._update)
        self.reload()

    def reload(self, select: str | None = None):
        cur = select or (self.s.prof.nome if self.s.prof else "Padrão")
        self._all = profiles.list_profiles()
        self.cmb.blockSignals(True)
        self.cmb.clear()
        for p in self._all:
            self.cmb.addItem(p.nome + ("  (do app)" if p.builtin else "") + ("  ⚠" if p.erros else ""), p.nome)
        i = max(0, self.cmb.findData(cur))
        self.cmb.setCurrentIndex(i)
        self.cmb.blockSignals(False)
        if self._all:
            self.s.load(self._all[i])

    def _update(self):
        p = self.s.prof
        if p is None:
            return
        if p.builtin:
            txt = ("Perfil que vem com o app (não é alterado). Ao salvar, o app grava uma cópia com o mesmo nome em "
                   f"<code>{html.escape(str(profiles.user_dir()))}</code>, que passa a valer; excluir a cópia volta "
                   "ao original.")
        elif p.path:
            txt = f"Arquivo: <code>{html.escape(str(p.path))}</code>"
        else:
            txt = f"Perfil novo, ainda não salvo (vai para <code>{html.escape(str(profiles.user_dir()))}</code>)"
        if p.erros:
            txt += "<br><span style='color:#b00'>Problemas: " + html.escape("; ".join(p.erros)) + "</span>"
        if self.s.dirty:
            txt += "  <b style='color:#c60'>• mudanças não salvas</b>"
        self.lbl.setText(txt)

    def confirm_discard(self) -> bool:
        if not self.s.dirty:
            return True
        r = QtWidgets.QMessageBox.question(self, "Mudanças não salvas",
                                           f"O perfil '{self.s.prof.nome}' tem mudanças não salvas. Descartar?")
        return r == QtWidgets.QMessageBox.Yes

    def _on_pick(self, i):
        if not self.confirm_discard():
            self.cmb.setCurrentIndex(max(0, self.cmb.findData(self.s.prof.nome)))
            return
        self.s.load(self._all[i])

    def _add_new(self, prof):
        self.s.prof = prof
        self.s.dirty = True
        self.cmb.blockSignals(True)
        self.cmb.addItem(prof.nome + "  (novo)", prof.nome)
        self.cmb.setCurrentIndex(self.cmb.count() - 1)
        self.cmb.blockSignals(False)
        self._all.append(prof)
        self.s.changed.emit()
        self.s.state.emit()

    def _ask_name(self, title, default):
        nome, ok = QtWidgets.QInputDialog.getText(self, title, "Nome do perfil:", text=default)
        nome = nome.strip()
        if not ok or not nome:
            return None
        if profiles.get(nome) is not None:
            QtWidgets.QMessageBox.warning(self, title, "Já existe um perfil com esse nome.")
            return None
        return nome

    def duplicate(self):
        nome = self._ask_name("Duplicar perfil", f"{self.s.prof.nome} (cópia)")
        if nome:
            self._add_new(self.s.prof.copy(nome))

    def new_empty(self):
        nome = self._ask_name("Novo perfil", "Meu perfil")
        if nome:
            self._add_new(profiles.Profile({"nome": nome, "descricao": "", "aplica_a": {"ensaios": ["*"], "tipos": []},
                                            "prioridade": 0, "parametros": {}, "variaveis": {}, "regras": []}))

    def save(self):
        try:
            path = profiles.save(self.s.prof)
        except ValueError as ex:
            QtWidgets.QMessageBox.warning(self, "Salvar perfil", f"O perfil tem problemas:\n{ex}")
            return
        self.s.dirty = False
        nome = self.s.prof.nome
        self.reload(select=nome)
        self.s.saved.emit(nome)
        QtWidgets.QToolTip.showText(QtGui.QCursor.pos(), f"Salvo em {path}")

    def import_profile(self):
        if not self.confirm_discard():
            return
        f, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Abrir perfil", "", "Perfil (*.yaml *.yml)")
        if not f:
            return
        try:
            p = profiles.import_file(f)
        except Exception as ex:  # noqa: BLE001
            QtWidgets.QMessageBox.warning(self, "Abrir perfil", str(ex))
            return
        self.s.dirty = False
        self.reload(select=p.nome)
        self.s.saved.emit(p.nome)

    def export_profile(self):
        f, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Salvar perfil como YAML",
                                                     f"{profiles.slug(self.s.prof.nome)}.yaml", "Perfil (*.yaml)")
        if f:
            profiles.export(self.s.prof, f)

    def delete_profile(self):
        p = self.s.prof
        if p.builtin:
            QtWidgets.QMessageBox.information(self, "Excluir", "O perfil que vem com o app não pode ser apagado.")
            return
        if p.path is not None:
            r = QtWidgets.QMessageBox.question(self, "Excluir perfil", f"Apagar o arquivo {p.path}?")
            if r != QtWidgets.QMessageBox.Yes:
                return
            profiles.delete(p)
        self.s.dirty = False
        self.reload(select="Padrão")
        self.s.saved.emit("")


# ====================================================================== aba Perfis
class KeyValueTable(QtWidgets.QWidget):
    """Tabela nome | valor | usado em | descrição (parâmetros e variáveis)."""
    edited = QtCore.Signal()

    def __init__(self, value_label: str, value_help: str, parent=None):
        super().__init__(parent)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.table = QtWidgets.QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Nome", value_label, "Usado em", "Descrição"])
        # colunas com largura própria (arrastáveis) e barra de rolagem horizontal:
        # o texto não é cortado quando o painel fica estreito
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QtWidgets.QHeaderView.Interactive)
        hh.setStretchLastSection(False)
        hh.moveSection(2, 1)        # “Usado em” logo depois do nome (expressões são longas)
        self.table.setHorizontalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
        self.table.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOn)
        self.table.setTextElideMode(QtCore.Qt.ElideNone)
        self.table.setWordWrap(False)
        self.table.verticalHeader().hide()
        self.table.horizontalHeaderItem(1).setToolTip(value_help)
        self.table.horizontalHeaderItem(2).setToolTip(
            "Regras (códigos) e variáveis que usam este nome, nas expressões ou nas mensagens. "
            "“não usado” = pode ser removido ou falta usá-lo numa regra.")
        self._uso: dict = {}
        self.table.itemChanged.connect(lambda *_: self.edited.emit())
        lay.addWidget(self.table)
        row = QtWidgets.QHBoxLayout()
        b1 = QtWidgets.QPushButton("➕ Adicionar")
        b1.clicked.connect(self.add)
        b2 = QtWidgets.QPushButton("Remover selecionado")
        b2.clicked.connect(self.remove)
        row.addWidget(b1)
        row.addWidget(b2)
        row.addStretch(1)
        lay.addLayout(row)

    def set(self, values: dict, descr: dict):
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        for k, v in values.items():
            self._row(k, _fmt(v), descr.get(k, ""))
        self.table.blockSignals(False)
        self.set_usage(self._uso)
        self.fit_columns()

    def set_usage(self, uso: dict):
        """Preenche a coluna “Usado em” (só leitura)."""
        self._uso = uso or {}
        self.table.blockSignals(True)
        for r in range(self.table.rowCount()):
            k = (self.table.item(r, 0).text() if self.table.item(r, 0) else "").strip()
            onde = self._uso.get(k)
            it = QtWidgets.QTableWidgetItem(", ".join(onde) if onde else ("não usado" if k in self._uso else ""))
            it.setFlags(QtCore.Qt.ItemIsEnabled | QtCore.Qt.ItemIsSelectable)
            it.setForeground(QtGui.QColor("#555" if onde else "#a65f00"))
            it.setToolTip(", ".join(onde) if onde else "Nenhuma regra ou variável usa este nome")
            self.table.setItem(r, 2, it)
        self.table.blockSignals(False)

    def fit_columns(self):
        """Cada coluna do tamanho do maior texto (limite 900 px); o resto rola."""
        self.table.resizeColumnsToContents()
        for c, minimo, maximo in ((0, 140, 900), (1, 160, 900), (2, 90, 240), (3, 220, 900)):
            self.table.setColumnWidth(c, min(max(self.table.columnWidth(c) + 16, minimo), maximo))

    def _row(self, k, v, d):
        r = self.table.rowCount()
        self.table.insertRow(r)
        for c, val in ((0, k), (1, v), (3, d)):
            it = QtWidgets.QTableWidgetItem(str(val))
            if c == 1:
                it.setFont(mono())
            self.table.setItem(r, c, it)
        it = QtWidgets.QTableWidgetItem("")
        it.setFlags(QtCore.Qt.ItemIsEnabled | QtCore.Qt.ItemIsSelectable)
        self.table.setItem(r, 2, it)

    def add(self):
        self.table.blockSignals(True)
        self._row("novo_nome", "0", "")
        self.table.blockSignals(False)
        self.table.editItem(self.table.item(self.table.rowCount() - 1, 0))
        self.edited.emit()

    def remove(self):
        rows = sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True)
        for r in rows:
            self.table.removeRow(r)
        if rows:
            self.edited.emit()

    def get(self, numeric: bool) -> tuple[dict, dict]:
        vals, descr = {}, {}
        for r in range(self.table.rowCount()):
            k = (self.table.item(r, 0).text() if self.table.item(r, 0) else "").strip()
            if not k:
                continue
            v = self.table.item(r, 1).text() if self.table.item(r, 1) else ""
            vals[k] = _num_or_text(v) if numeric else v.strip()
            d = (self.table.item(r, 3).text() if self.table.item(r, 3) else "").strip()
            if d:
                descr[k] = d
        return vals, descr


class PerfisTab(QtWidgets.QWidget):
    def __init__(self, session: ProfileSession, parent=None):
        super().__init__(parent)
        self.s = session
        self._loading = False
        lay = QtWidgets.QVBoxLayout(self)
        lay.addWidget(info_box(
            "Um <b>perfil</b> é o conjunto de verificações que roda num ensaio. É um arquivo YAML com três partes: "
            "os <b>parâmetros</b> (limites com nome, à esquerda), as <b>variáveis</b> (expressões com nome, à direita) "
            "e as <b>regras</b> (aba Verificações), que usam os dois.",
            "O perfil é escolhido à mão ao abrir a pasta (ou na barra da área Ensaios) e vale para todos os ensaios "
            "da lista. O perfil <i>Padrão</i> vem com o app: ao salvar, o app grava uma cópia com o mesmo nome na "
            "pasta de configuração, que passa a valer; excluir a cópia volta ao original. Use <b>Duplicar…</b> "
            "para ter vários perfis (ex. um para o rig antigo e outro para o rig réplica).",
            "Mudar o valor de um parâmetro muda todas as regras que o usam. Uma variável pode usar sinais, "
            "parâmetros, funções e outras variáveis. A descrição aparece aqui e na Ajuda."))

        box = QtWidgets.QGroupBox("Identificação")
        form = QtWidgets.QFormLayout(box)
        self.ed_nome = QtWidgets.QLineEdit()
        self.ed_desc = QtWidgets.QLineEdit()
        tips = {
            self.ed_nome: "Nome que aparece nas listas e nos relatórios. Também vira o nome do arquivo.",
            self.ed_desc: "Para que serve este perfil (texto livre); aparece ao escolher o perfil.",
        }
        for w, t in tips.items():
            w.setToolTip(t)
        for lab, w in (("Nome", self.ed_nome), ("Descrição", self.ed_desc)):
            row = QtWidgets.QHBoxLayout()
            row.addWidget(w, 1)
            row.addWidget(help_label(tips[w]))
            form.addRow(lab + ":", row)
        for w in (self.ed_nome, self.ed_desc):
            w.textEdited.connect(self._edited)
        lay.addWidget(box)

        split = QtWidgets.QSplitter()
        b1 = QtWidgets.QGroupBox("Parâmetros (limites com nome)")
        l1 = QtWidgets.QVBoxLayout(b1)
        l1.addWidget(QtWidgets.QLabel("<small>Use o nome nas regras, ex. <code>flow_lpm &gt; vazao_min_lpm</code>. "
                                      "Mudar o valor aqui muda todas as regras que o usam.</small>"))
        self.params = KeyValueTable("Valor", "Número (ou expressão que dê um número)")
        self.params.edited.connect(self._edited)
        l1.addWidget(self.params)
        b2 = QtWidgets.QGroupBox("Variáveis (expressões com nome)")
        l2 = QtWidgets.QVBoxLayout(b2)
        l2.addWidget(QtWidgets.QLabel("<small>Ex. <code>aquecedor_ligado = duty_pct &gt;= duty_min_pct and "
                                      "flow_lpm &gt;= vazao_min_lpm</code>. Podem ser usadas nas regras e "
                                      "em outras variáveis.</small>"))
        self.vars = KeyValueTable("Expressão", "Expressão (veja a Ajuda): sinais, parâmetros, funções")
        self.vars.edited.connect(self._edited)
        l2.addWidget(self.vars)
        split.addWidget(b1)
        split.addWidget(b2)
        b3 = QtWidgets.QGroupBox("Funções e nomes que as expressões podem usar")
        l3 = QtWidgets.QVBoxLayout(b3)
        self.func_filter = QtWidgets.QLineEdit(placeholderText="filtrar (ex. mediana, derivada)…")
        self.func_doc = QtWidgets.QTextBrowser()
        self.func_filter.textChanged.connect(self._fill_funcs)
        l3.addWidget(self.func_filter)
        l3.addWidget(self.func_doc)
        split.addWidget(b3)
        split.setSizes([420, 520, 360])
        self._fill_funcs("")
        lay.addWidget(split, 1)
        self.lbl_err = QtWidgets.QLabel()
        self.lbl_err.setStyleSheet("color:#b00")
        self.lbl_err.setWordWrap(True)
        lay.addWidget(self.lbl_err)
        self.s.changed.connect(self.fill)

    def _fill_funcs(self, filtro):
        f = str(filtro).strip().lower()
        ok = lambda *t: not f or any(f in str(x).lower() for x in t)
        linhas = "".join(f"<tr><td><code>{html.escape(sig)}</code></td><td>{html.escape(d)}</td></tr>"
                         for nome, (sig, d) in expr.FUNCOES.items() if ok(nome, sig, d))
        extra = "".join(f"<tr><td><code>{html.escape(k)}</code></td><td>{html.escape(v)}</td></tr>"
                        for k, v in expr.VARIAVEIS_EXTRA.items() if ok(k, v))
        ops = "".join(f"<tr><td><code>{html.escape(o)}</code></td><td>{html.escape(d)}</td></tr>"
                      for o, d in expr.OPERADORES)
        self.func_doc.setHtml(
            "<p style='margin:0'><small>Escreva como em Python. Sinais pelo nome (Configuração › Sinais). "
            "Funções que devolvem <i>um número</i> resumem o trecho; as outras valem a cada instante.</small></p>"
            f"<p style='margin:6px 0 2px'><b>Operadores</b></p><table border=1 cellspacing=0 cellpadding=3 "
            f"width='100%'>{ops}</table><p style='margin:6px 0 2px'><b>Funções</b></p>"
            f"<table border=1 cellspacing=0 cellpadding=3 width='100%'>{linhas}</table>"
            + (f"<p style='margin:6px 0 2px'><b>Nomes prontos</b></p><table border=1 cellspacing=0 cellpadding=3 "
               f"width='100%'>{extra}</table>" if extra else ""))

    def fill(self):
        p = self.s.prof
        if p is None:
            return
        self._loading = True
        d = p.data
        self.ed_nome.setText(p.nome)
        self.ed_desc.setText(p.descricao)
        descr = d.get("descricoes") or {}
        uso = profiles.uso(d)
        self.params._uso = self.vars._uso = uso
        self.params.set(p.parametros, descr)
        self.vars.set(p.variaveis, descr)
        self._loading = False
        self.lbl_err.setText("")

    def refresh_usage(self):
        if self.s.prof is None:
            return
        uso = profiles.uso(self.s.prof.data)
        self.params.set_usage(uso)
        self.vars.set_usage(uso)

    def showEvent(self, ev):
        super().showEvent(ev)
        self.refresh_usage()    # as regras podem ter mudado na aba Verificações

    def _edited(self, *_):
        if self._loading or self.s.prof is None:
            return
        d = self.s.prof.data
        d["nome"] = self.ed_nome.text().strip()
        d["descricao"] = self.ed_desc.text().strip()
        d.pop("aplica_a", None)
        d.pop("prioridade", None)
        pv, pd_ = self.params.get(numeric=True)
        vv, vd = self.vars.get(numeric=False)
        d["parametros"], d["variaveis"] = pv, vv
        descr = {**pd_, **vd}
        if descr or "descricoes" in d:
            d["descricoes"] = descr
        self.refresh_usage()
        errs = [e for e in profiles.validate(d) if e.startswith(("parâmetro", "variável", "falta"))]
        self.lbl_err.setText("<br>".join(map(html.escape, errs)))
        self.s.touch()


# ====================================================================== aba Verificações
class ExprEdit(QtWidgets.QLineEdit):
    focused = QtCore.Signal(object)

    def focusInEvent(self, ev):
        self.focused.emit(self)
        super().focusInEvent(ev)


class MapEdit(QtWidgets.QPlainTextEdit):
    """Campo 'tipo: a, b, c' (uma linha por chave)."""

    def set_value(self, d: dict):
        self.setPlainText("\n".join(f"{k}: {', '.join(map(str, v or []))}" for k, v in (d or {}).items()))

    def value(self) -> dict:
        out = {}
        for ln in self.toPlainText().splitlines():
            if ":" in ln:
                k, v = ln.split(":", 1)
                if k.strip():
                    out[k.strip()] = _split(v)
        return out


class VerificacoesTab(QtWidgets.QWidget):
    COLS = ["Ativa", "Código", "Tipo", "Título", "Nível", "No ensaio aberto"]

    def __init__(self, session: ProfileSession, parent=None):
        super().__init__(parent)
        self.s = session
        self._editing: int | None = None       # índice da regra em edição
        self._widgets: dict = {}
        self._last_expr = None
        lay = QtWidgets.QVBoxLayout(self)
        lay.addWidget(info_box(
            "Cada linha da tabela é uma <b>regra</b> do perfil em edição. Marque <i>Ativa</i> para ligar ou desligar; "
            "clique numa regra para editá-la no formulário à direita (passe o mouse em cada campo ou no ⓘ para "
            "ver o que ele faz). <b>➕ Nova regra</b> mostra os tipos, cada um com a sua explicação.",
            "<b>✔ Aplicar</b> guarda a regra no perfil em edição; <b>▶ Testar</b> roda a regra no ensaio aberto na "
            "área Ensaios, sem salvar. Nada vale de verdade até clicar <b>💾 Salvar</b> no alto. "
            "<b>YAML do perfil</b> mostra o arquivo inteiro para ler ou editar direto.",
            "Nas expressões: sinais (aba Sinais), parâmetros e variáveis (aba Perfis), números, + − × ÷, "
            "comparações, <i>and / or / not</i> (como em Python; ! && || também valem) e as funções da Ajuda. A lista <i>Nomes disponíveis</i> mostra tudo "
            "o que dá para usar; duplo clique insere o nome.", aberto=False))
        top = QtWidgets.QHBoxLayout()
        self.btn_form = QtWidgets.QPushButton("Formulário")
        self.btn_yaml = QtWidgets.QPushButton("YAML do perfil")
        for b in (self.btn_form, self.btn_yaml):
            b.setCheckable(True)
        self.btn_form.setChecked(True)
        self.btn_form.setToolTip("Editar as regras uma a uma, com campos e explicações")
        self.btn_yaml.setToolTip("Ler e escrever o arquivo YAML do perfil inteiro (parâmetros, variáveis e regras)")
        self.btn_form.clicked.connect(lambda: self._mode(0))
        self.btn_yaml.clicked.connect(lambda: self._mode(1))
        top.addWidget(QtWidgets.QLabel("Ver como:"))
        top.addWidget(self.btn_form)
        top.addWidget(self.btn_yaml)
        top.addStretch(1)
        lay.addLayout(top)
        self.stack = QtWidgets.QStackedWidget()
        self.stack.addWidget(self._build_form())
        self.stack.addWidget(self._build_yaml())
        lay.addWidget(self.stack, 1)
        self.s.changed.connect(self.refresh)

    # ------------------------------------------------------------------ montagem
    def _build_form(self):
        w = QtWidgets.QWidget()
        split = QtWidgets.QSplitter(w)
        lay = QtWidgets.QHBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(split)

        left = QtWidgets.QWidget()
        ll = QtWidgets.QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        self.filter = QtWidgets.QLineEdit(placeholderText="filtrar regras (código, título, tipo)…")
        self.filter.textChanged.connect(self._filter)
        ll.addWidget(self.filter)
        self.table = QtWidgets.QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().hide()
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(3, QtWidgets.QHeaderView.Stretch)
        self.table.setWordWrap(False)
        for c in (0, 1, 2, 4, 5):
            hh.setSectionResizeMode(c, QtWidgets.QHeaderView.ResizeToContents)
        self.table.itemSelectionChanged.connect(self._on_select)
        self.table.itemChanged.connect(self._on_check)
        ll.addWidget(self.table, 1)
        bl = QtWidgets.QHBoxLayout()
        self.btn_new = QtWidgets.QPushButton("➕ Nova regra")
        self.btn_new.setToolTip("Escolha o tipo de regra; passe o mouse em cada tipo para ver o que ele faz")
        menu = QtWidgets.QMenu(self)
        menu.setToolTipsVisible(True)
        for tipo, spec in rules.TIPOS.items():
            a = menu.addAction(spec["titulo"], lambda t=tipo: self.new_rule(t))
            a.setToolTip(spec["descricao"])
        self.btn_new.setMenu(menu)
        b_dup = QtWidgets.QPushButton("Duplicar")
        b_dup.setToolTip("Cria uma cópia da regra selecionada, com outro código")
        b_dup.clicked.connect(self.duplicate_rule)
        b_del = QtWidgets.QPushButton("Excluir")
        b_del.setToolTip("Remove a regra do perfil (só vale depois de salvar)")
        b_del.clicked.connect(self.delete_rule)
        b_all = QtWidgets.QPushButton("▶ Testar todas")
        b_all.setToolTip("Roda todas as regras ativas no ensaio aberto (aba Ensaios), sem salvar")
        b_all.clicked.connect(self.test_all)
        for b in (self.btn_new, b_dup, b_del, b_all):
            bl.addWidget(b)
        bl.addStretch(1)
        ll.addLayout(bl)
        split.addWidget(left)

        right = QtWidgets.QWidget()
        rl = QtWidgets.QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        self.editor_title = QtWidgets.QLabel("<b>Regra</b>")
        self.editor_title.setWordWrap(True)
        rl.addWidget(self.editor_title)
        vsplit = QtWidgets.QSplitter(QtCore.Qt.Vertical)
        top = QtWidgets.QWidget()
        tl = QtWidgets.QVBoxLayout(top)
        tl.setContentsMargins(0, 0, 0, 0)
        self.scroll = QtWidgets.QScrollArea()
        self.scroll.setWidgetResizable(True)
        tl.addWidget(self.scroll, 1)
        eb = QtWidgets.QHBoxLayout()
        self.btn_apply = QtWidgets.QPushButton("✔ Aplicar")
        self.btn_apply.setToolTip("Guarda as mudanças desta regra no perfil em edição (salve o perfil depois)")
        self.btn_apply.clicked.connect(lambda: self.apply_rule())
        self.btn_test = QtWidgets.QPushButton("▶ Testar no ensaio aberto")
        self.btn_test.setToolTip("Roda só esta regra no ensaio aberto, com o que está no formulário")
        self.btn_test.clicked.connect(self.test_current)
        eb.addWidget(self.btn_apply)
        eb.addWidget(self.btn_test)
        eb.addStretch(1)
        tl.addLayout(eb)
        vsplit.addWidget(top)
        self.bottom = QtWidgets.QTabWidget()
        self.result = QtWidgets.QTextBrowser()
        self.bottom.addTab(self.result, "Resultado do teste")
        self.bottom.setTabToolTip(0, "O que a regra encontrou no ensaio aberto na aba Ensaios")
        names = QtWidgets.QWidget()
        sl = QtWidgets.QVBoxLayout(names)
        sl.setContentsMargins(4, 4, 4, 4)
        self.sig_filter = QtWidgets.QLineEdit(placeholderText="filtrar… (duplo clique insere o nome no último campo de expressão)")
        self.sig_list = QtWidgets.QListWidget()
        self.sig_list.itemDoubleClicked.connect(self._insert_name)
        self.sig_filter.textChanged.connect(self._filter_names)
        sl.addWidget(self.sig_filter)
        sl.addWidget(self.sig_list)
        self.bottom.addTab(names, "Nomes disponíveis")
        self.bottom.setTabToolTip(1, "Sinais do ensaio aberto, parâmetros e variáveis do perfil e variáveis do app")
        vsplit.addWidget(self.bottom)
        vsplit.setStretchFactor(0, 3)
        vsplit.setStretchFactor(1, 1)
        vsplit.setSizes([560, 200])
        rl.addWidget(vsplit, 1)
        split.addWidget(right)
        split.setSizes([520, 680])
        self._empty_editor()
        return w

    def _build_yaml(self):
        w = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lab = QtWidgets.QLabel("Este é o arquivo YAML do perfil em edição. Edite e clique <b>Aplicar YAML</b> para "
                               "conferir e carregar no formulário; depois <b>💾 Salvar</b> no alto. "
                               "Para abrir ou gravar um arquivo, use <b>Abrir YAML…</b> / <b>Salvar como YAML…</b>.")
        lab.setWordWrap(True)
        lay.addWidget(lab)
        self.yaml_edit = QtWidgets.QPlainTextEdit()
        self.yaml_edit.setFont(mono())
        self.yaml_edit.setLineWrapMode(QtWidgets.QPlainTextEdit.NoWrap)
        lay.addWidget(self.yaml_edit, 1)
        row = QtWidgets.QHBoxLayout()
        b1 = QtWidgets.QPushButton("✔ Aplicar YAML")
        b1.setToolTip("Confere o texto e carrega no perfil em edição")
        b1.clicked.connect(self.apply_yaml)
        b2 = QtWidgets.QPushButton("Descartar edição do texto")
        b2.setToolTip("Volta o texto ao perfil em edição")
        b2.clicked.connect(self._fill_yaml)
        row.addWidget(b1)
        row.addWidget(b2)
        row.addStretch(1)
        lay.addLayout(row)
        self.yaml_err = QtWidgets.QLabel()
        self.yaml_err.setWordWrap(True)
        self.yaml_err.setStyleSheet("color:#b00")
        lay.addWidget(self.yaml_err)
        return w

    def _mode(self, i):
        if i == 1 and self._editing is not None and not self.apply_rule(quiet=True):
            self.btn_form.setChecked(True)
            self.btn_yaml.setChecked(False)
            return
        self.btn_form.setChecked(i == 0)
        self.btn_yaml.setChecked(i == 1)
        if i == 1:
            self._fill_yaml()
        self.stack.setCurrentIndex(i)

    # ------------------------------------------------------------------ YAML
    def _fill_yaml(self):
        if self.s.prof is None:
            return
        txt = yaml.safe_dump(self.s.prof.data, allow_unicode=True, sort_keys=False, width=110)
        self.yaml_edit.setPlainText(txt)
        self.yaml_err.setText("")

    def apply_yaml(self):
        try:
            data = yaml.safe_load(self.yaml_edit.toPlainText()) or {}
        except yaml.YAMLError as ex:
            mark = getattr(ex, "problem_mark", None)
            where = f" (linha {mark.line + 1}, coluna {mark.column + 1})" if mark else ""
            self.yaml_err.setText(f"YAML inválido{where}: {html.escape(str(getattr(ex, 'problem', ex)))}")
            return
        errs = profiles.validate(data)
        if errs:
            self.yaml_err.setText("Problemas:<br>• " + "<br>• ".join(map(html.escape, errs)))
            return
        self.s.prof.data = data
        self.s.prof.data.setdefault("regras", [])
        self.yaml_err.setText("<span style='color:#060'>YAML aplicado ao perfil em edição.</span>")
        self._editing = None
        self.s.touch(redraw=True)

    # ------------------------------------------------------------------ tabela
    def refresh(self):
        self._editing = None
        self._fill_table()
        self._empty_editor()
        self._fill_names()
        if self.stack.currentIndex() == 1:
            self._fill_yaml()

    def _fill_table(self, keep: int | None = None):
        regras = self.s.prof.regras if self.s.prof else []
        self.table.blockSignals(True)
        self.table.setRowCount(len(regras))
        for i, r in enumerate(regras):
            tipo = r.get("tipo", "?")
            spec = rules.TIPOS.get(tipo, {"titulo": tipo, "descricao": "tipo desconhecido"})
            chk = QtWidgets.QTableWidgetItem()
            chk.setFlags(QtCore.Qt.ItemIsUserCheckable | QtCore.Qt.ItemIsEnabled | QtCore.Qt.ItemIsSelectable)
            chk.setCheckState(QtCore.Qt.Unchecked if r.get("ativa", True) is False else QtCore.Qt.Checked)
            chk.setToolTip("Marque para a regra rodar")
            self.table.setItem(i, 0, chk)
            vals = [str(r.get("id", "")), spec.get("curto", spec["titulo"]), str(r.get("nome", "")), str(r.get("nivel", "aviso")), ""]
            for c, v in enumerate(vals, 1):
                it = QtWidgets.QTableWidgetItem(v)
                it.setToolTip(f"<b>{html.escape(spec['titulo'])}</b>: {html.escape(spec['descricao'])}"
                              + (f"<br><br>{html.escape(str(r.get('mensagem', '')))}" if r.get("mensagem") else ""))
                self.table.setItem(i, c, it)
        self.table.blockSignals(False)
        self._filter(self.filter.text())
        if keep is not None:
            self._select(keep)

    def _select(self, i):
        self.table.blockSignals(True)
        self.table.selectRow(i)
        self.table.blockSignals(False)

    def _filter(self, txt):
        for i in range(self.table.rowCount()):
            text = " ".join(self.table.item(i, c).text() for c in (1, 2, 3))
            self.table.setRowHidden(i, txt.lower() not in text.lower())

    def _on_check(self, item):
        if item.column() != 0:
            return
        r = self.s.prof.regras[item.row()]
        r["ativa"] = item.checkState() == QtCore.Qt.Checked
        if self._editing == item.row() and "ativa" in self._widgets:
            self._widgets["ativa"].setChecked(r["ativa"])
        self.s.touch()

    def _on_select(self):
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return
        i = rows[0].row()
        if i == self._editing:
            return
        if self._editing is not None and not self.apply_rule(quiet=True):
            self._select(self._editing)
            return
        self._select(i)
        self._open(i)

    # ------------------------------------------------------------------ editor
    def _new_box(self):
        old = self.scroll.takeWidget()
        if old is not None:
            old.hide()
            old.deleteLater()
        self._last_expr = None
        box = QtWidgets.QWidget()
        self.editor_lay = QtWidgets.QVBoxLayout(box)
        self.scroll.setWidget(box)
        self._widgets = {}

    def _empty_editor(self):
        self._new_box()
        self._editing = None
        self.editor_title.setText("<b>Regra</b>")
        lab = QtWidgets.QLabel(
            "Escolha uma regra na lista para ver e mudar, ou crie uma com <b>➕ Nova regra</b>.<br><br>"
            "Todas as regras do app estão no perfil: o programa só sabe avaliar os <b>tipos</b> de regra "
            "(passe o mouse em cada tipo no menu de Nova regra). Limites com nome ficam em "
            "<b>Perfis › Parâmetros</b>.")
        lab.setWordWrap(True)
        self.editor_lay.addWidget(lab)
        self.editor_lay.addStretch(1)
        self.btn_apply.setEnabled(False)
        self.btn_test.setEnabled(False)

    def _open(self, i):
        self._new_box()
        self._editing = i
        r = self.s.prof.regras[i]
        tipo = r.get("tipo", "faixa")
        spec = rules.TIPOS.get(tipo)
        self.btn_apply.setEnabled(True)
        self.btn_test.setEnabled(True)
        if spec is None:
            self.editor_title.setText(f"<b>{html.escape(str(r.get('id')))}</b>: tipo desconhecido '{tipo}'. "
                                      "Corrija no YAML.")
            return
        self.editor_title.setText(f"<b>{html.escape(str(r.get('id', '')))} · {html.escape(spec['titulo'])}</b>")
        d = QtWidgets.QLabel(spec["descricao"])
        d.setWordWrap(True)
        d.setStyleSheet("background:#eef4fb; padding:6px; border-radius:4px")
        self.editor_lay.addWidget(d)
        form = QtWidgets.QFormLayout()
        form.setFieldGrowthPolicy(QtWidgets.QFormLayout.AllNonFixedFieldsGrow)
        chk = QtWidgets.QCheckBox("Ativa")
        chk.setToolTip("Desmarcada: a regra fica no perfil, mas não roda")
        chk.setChecked(r.get("ativa", True) is not False)
        form.addRow(chk)
        self._widgets["ativa"] = chk
        sections = [("Geral", rules.COMUNS[:5]), (f"{spec['titulo']}", spec["campos"]),
                    ("Onde aplicar (opcional)", rules.COMUNS[5:])]
        for title, flds in sections:
            sep = QtWidgets.QLabel(f"<b>{html.escape(title)}</b>")
            sep.setStyleSheet("margin-top:8px")
            form.addRow(sep)
            for key, lab, kind, req, short, long_ in flds:
                w = self._make_field(kind, r.get(key), short)
                tip = f"<b>{html.escape(lab)}</b>{' (obrigatório)' if req else ''}<br>{html.escape(long_)}"
                if kind in ("expr", "escalar", "num"):
                    tip += ("<br><br><i>Expressão: sinais, parâmetros, variáveis, + − * /, comparações, and/or/not, "
                            "funções como media_movel(x, 60). Lista completa na Ajuda.</i>")
                w.setToolTip(tip)
                row = QtWidgets.QHBoxLayout()
                row.addWidget(w, 1)
                hl = help_label(tip)
                row.addWidget(hl)
                lbl = QtWidgets.QLabel(lab + (" *" if req else "") + ":")
                lbl.setToolTip(tip)
                form.addRow(lbl, row)
                self._widgets[key] = (w, kind)
        self.editor_lay.addLayout(form)
        self.lbl_err = QtWidgets.QLabel()
        self.lbl_err.setStyleSheet("color:#b00")
        self.lbl_err.setWordWrap(True)
        self.editor_lay.addWidget(self.lbl_err)
        self.editor_lay.addStretch(1)

    def _make_field(self, kind, v, placeholder):
        if isinstance(kind, tuple):
            w = QtWidgets.QComboBox()
            w.addItem("")
            w.addItems(list(kind))
            if v in kind:
                w.setCurrentText(str(v))
            return w
        if kind == "bool":
            w = QtWidgets.QCheckBox()
            w.setChecked(bool(v))
            return w
        if kind == "mapa":
            w = MapEdit()
            w.set_value(v if isinstance(v, dict) else {})
            w.setFont(mono())
            w.setMaximumHeight(110)
            w.setPlaceholderText("labview: duty_pct, flow_lpm\nhil: T_tank_in, T_tank_out")
            return w
        if kind == "lista":
            txt = ", ".join(map(str, v)) if isinstance(v, list) else _fmt(v)
            w = QtWidgets.QLineEdit(txt)
        elif kind in ("expr", "escalar", "num"):
            w = ExprEdit(_fmt(v))
            w.focused.connect(lambda ed: setattr(self, "_last_expr", ed))
            w.setFont(mono())
        else:
            w = QtWidgets.QLineEdit(_fmt(v))
        w.setPlaceholderText(placeholder)
        return w

    def _collect(self) -> dict:
        r = dict(self.s.prof.regras[self._editing])
        r["ativa"] = self._widgets["ativa"].isChecked()
        for key, val in self._widgets.items():
            if key == "ativa":
                continue
            w, kind = val
            if isinstance(kind, tuple):
                v = w.currentText() or None
            elif kind == "bool":
                v = True if w.isChecked() else None
            elif kind == "mapa":
                v = w.value() or None
            elif kind == "lista":
                v = _split(w.text()) or None
            elif kind == "num":
                v = _num_or_text(w.text())
            else:
                v = w.text().strip() or None
            if v is None:
                r.pop(key, None)
            else:
                r[key] = v
        return r

    def apply_rule(self, quiet=False) -> bool:
        if self._editing is None or self.s.prof is None:
            return True
        old = self.s.prof.regras[self._editing]
        if old.get("tipo") not in rules.TIPOS:
            return True
        r = self._collect()
        errs = rules.validate(r)
        if errs:
            self.lbl_err.setText("Corrija antes:<br>• " + "<br>• ".join(map(html.escape, errs)))
            return False
        ids = [str(x.get("id")) for j, x in enumerate(self.s.prof.regras) if j != self._editing]
        if str(r.get("id")) in ids:
            self.lbl_err.setText(f"Já existe uma regra com o código {html.escape(str(r.get('id')))}.")
            return False
        self.lbl_err.setText("")
        if r == old:
            return True
        self.s.prof.regras[self._editing] = r
        self.s.touch()
        self._fill_table(keep=self._editing)
        if not quiet:
            self.result.setHtml("Mudança aplicada ao perfil em edição. Use <b>💾 Salvar</b> no alto para gravar.")
        return True

    def new_rule(self, tipo):
        if not self.apply_rule(quiet=True):
            return
        rid = profiles.next_rule_id(self.s.prof)
        self.s.prof.regras.append(rules.new_rule(tipo, rid))
        self.s.touch()
        i = len(self.s.prof.regras) - 1
        self._fill_table(keep=i)
        self._open(i)

    def duplicate_rule(self):
        if self._editing is None or not self.apply_rule(quiet=True):
            return
        r = copy.deepcopy(self.s.prof.regras[self._editing])
        r["id"] = profiles.next_rule_id(self.s.prof)
        self.s.prof.regras.insert(self._editing + 1, r)
        self.s.touch()
        i = self._editing + 1
        self._fill_table(keep=i)
        self._open(i)

    def delete_rule(self):
        if self._editing is None:
            return
        r = self.s.prof.regras[self._editing]
        q = QtWidgets.QMessageBox.question(self, "Excluir regra", f"Excluir a regra {r.get('id')} ({r.get('nome')})?")
        if q != QtWidgets.QMessageBox.Yes:
            return
        del self.s.prof.regras[self._editing]
        self.s.touch()
        self._fill_table()
        self._empty_editor()

    # ------------------------------------------------------------------ nomes e testes
    def set_ensaio(self, e):
        self.s.ensaio = e
        self._fill_names()
        for i in range(self.table.rowCount()):
            self.table.item(i, 5).setText("")

    def _fill_names(self):
        self.sig_list.clear()
        p = self.s.prof
        items = []
        if p is not None:
            items += [(k, f"parâmetro = {_fmt(v)}") for k, v in p.parametros.items()]
            items += [(k, f"variável = {v}") for k, v in p.variaveis.items()]
        e = self.s.ensaio
        if e is not None:
            for c in e.df.columns:
                if c != "t_s":
                    info = schema.signal_info(c)
                    items.append((c, f"{info.label} [{info.unit}]"))
            try:
                ctx, _ = self.s.evaluator()
                items += [(f"Q_{k}", f"calor em {el.label} [W]") for k, el in ctx.elements.items()]
            except Exception:  # noqa: BLE001
                pass
        items += [(k.split(" ")[0], v) for k, v in expr.VARIAVEIS_EXTRA.items() if not k.startswith("<")]
        for n, d in items:
            it = QtWidgets.QListWidgetItem(f"{n}   —   {d}")
            it.setData(QtCore.Qt.UserRole, n)
            self.sig_list.addItem(it)
        self._filter_names(self.sig_filter.text())

    def _filter_names(self, txt):
        for i in range(self.sig_list.count()):
            it = self.sig_list.item(i)
            it.setHidden(txt.lower() not in it.text().lower())

    def _insert_name(self, item):
        w = self._last_expr
        name = item.data(QtCore.Qt.UserRole)
        if w is None or not w.isVisible():
            QtWidgets.QApplication.clipboard().setText(name)
            self.result.setHtml("Nome copiado. Clique num campo de expressão antes para inserir direto.")
            return
        w.insert(name)
        w.setFocus()

    def _need_ensaio(self) -> bool:
        self.bottom.setCurrentIndex(0)
        if self.s.ensaio is None:
            self.result.setHtml("Abra um ensaio na área <b>Ensaios</b> para testar.")
            return False
        return True

    def test_current(self):
        if self._editing is None or not self._need_ensaio() or not self.apply_rule(quiet=True):
            return
        try:
            ctx, ev = self.s.evaluator()
            run = checks.run_rule(ctx, self.s.prof.regras[self._editing], ev)
        except Exception as ex:  # noqa: BLE001
            self.result.setHtml(f"<b>Falha:</b> {html.escape(str(ex))}")
            return
        self._result_cell(self._editing, run)
        self.result.setHtml(_run_html(self.s.ensaio.name, run))

    def test_all(self):
        if not self._need_ensaio() or not self.apply_rule(quiet=True):
            return
        ctx, ev = self.s.evaluator()
        n_al, n_na = 0, 0
        for i, r in enumerate(self.s.prof.regras):
            if r.get("ativa", True) is False:
                self.table.item(i, 5).setText("desligada")
                continue
            run = checks.run_rule(ctx, r, ev)
            self._result_cell(i, run)
            n_al += len(run.alertas)
            n_na += not run.avaliada
        self.result.setHtml(f"<b>{html.escape(self.s.ensaio.name)}</b>: {n_al} alerta(s) com este perfil "
                            f"(como está, mesmo sem salvar); {n_na} regra(s) não avaliada(s). Passe o mouse na "
                            "coluna 'No ensaio aberto' para ver o motivo.")

    def _result_cell(self, i, run):
        it = self.table.item(i, 5)
        it.setText("não avaliada" if not run.avaliada else "ok" if not run.alertas else f"{len(run.alertas)} alerta(s)")
        tip = run.motivo or "\n".join(f"{a.nivel}: {a.titulo}" for a in run.alertas[:10])
        it.setToolTip(tip)


def _run_html(name, run) -> str:
    if not run.avaliada:
        return f"<b>{html.escape(name)}</b>: regra <b>não avaliada</b> ({html.escape(run.motivo or 'faltam sinais')})."
    if not run.alertas:
        return f"<b>{html.escape(name)}</b>: nenhum alerta. ✔"
    items = "".join(
        f"<li><b>{a.nivel}</b> · {html.escape(a.titulo)}"
        f"{'' if a.t_ini is None else f' ({a.t_ini / 60:.1f}–{(a.t_fim or a.t_ini) / 60:.1f} min)'}"
        f"<br><small>{html.escape(a.detalhe)}</small></li>" for a in run.alertas[:20])
    return f"<b>{html.escape(name)}</b>: {len(run.alertas)} alerta(s)<ul>{items}</ul>"


# ====================================================================== arquivos de configuração
FILE_INFO = {
    "leitura": ("Leitura de arquivos",
                "Como os arquivos de um ensaio viram um dataset único.",
                "<ol><li>Ao abrir uma pasta você escolhe se <b>cada pasta com dados é um ensaio</b> (junta os "
                "arquivos dela) ou se <b>cada arquivo é um ensaio</b>. São lidos os arquivos de "
                "<code>extensoes</code>; se o mesmo arquivo existe em .csv e .mat, vale a ordem de "
                "<code>preferir</code>.</li>"
                "<li>Cada arquivo é ligado a uma <b>fonte de dados</b> (um equipamento: LabVIEW, logger Keysight, "
                "Orion, fonte Cinergia…) pela expressão regular <code>arquivo</code>; vale a primeira que casar. "
                "<code>leitor</code> diz o formato (opcional: sem ele o app reconhece pelo conteúdo); "
                "<code>leitor: ignorar</code> descarta o arquivo.</li>"
                "<li>Cada fonte é lida como uma tabela no tempo e as colunas viram sinais (aba Sinais).</li>"
                "<li>A fonte <code>principal: true</code> é a referência de tempo. As outras são "
                "<b>sincronizadas</b> com ela pelo primeiro sinal de <code>sincronizar.sinais</code> que as duas "
                "têm (ex. <code>V_mod</code>, a tensão da bateria, que é a mesma em qualquer fonte), buscando o "
                "atraso em ±<code>janela_s</code> em torno do que os relógios dizem.</li>"
                "<li>Tudo é unido no eixo de tempo da principal. Sinal presente em mais de uma fonte: vale o alias "
                "de maior preferência (aba Sinais).</li></ol>"),
    "signals": ("Sinais",
                "O nome único de cada medida e as colunas que viram esse sinal.",
                "<ul><li>Cada sinal tem <code>label</code> (nome nos gráficos), <code>unit</code>, <code>group</code> "
                "e <code>aliases</code>: os nomes de coluna dos arquivos que viram esse sinal (sem diferenciar "
                "maiúsculas, espaços, _ e parênteses).</li>"
                "<li>A lista de aliases é uma <b>ordem de preferência</b>: se duas colunas casam com o mesmo sinal "
                "(na mesma fonte ou em fontes diferentes), vale a primeira da lista que tiver dados.</li>"
                "<li>Coluna que não casa com nenhum alias continua disponível com o <b>nome original</b> e gera o "
                "aviso L04. Para dar um nome a ela, acrescente-a aos aliases de um sinal (ou crie um sinal).</li>"
                "<li><code>patterns</code> gera sinais numerados (ex. BT1…BT30 → T_cell_01…30); "
                "<code>time_columns</code> diz quais colunas são o tempo.</li>"
                "<li>Vale para todos os ensaios: configure antes de ler. Ao salvar, o ensaio aberto é relido.</li></ul>"),
    "graficos": ("Gráficos",
                 "Os gráficos da área Ensaios e do relatório HTML.",
                 "<ul><li>Cada item de <code>paineis</code> é um gráfico, de cima para baixo.</li>"
                 "<li>O gráfico mostra <b>só</b> o que está no painel: <code>sinais</code> (eixo esquerdo), "
                 "<code>sinais_y2</code> (eixo direito, só existe se houver sinais_y2) e <code>faixa</code>. Aceitam o "
                 "nome do sinal ou o nome original da coluna, e * ou ? (ex. <code>T_plate_*</code>, <code>BT*</code>). "
                 "Sinal que o ensaio não tem é ignorado; nome desconhecido aparece em cinza no título.</li>"
                 "<li><code>faixa</code>: lista de sinais desenhados como uma faixa cinza mín–máx (ex. "
                 "<code>[\"T_cell_*\"]</code>); sem ela, nenhuma faixa. Opcionais: <code>faixa_ignorar_desvio_K</code> "
                 "(tira sensores que fogem da mediana) e <code>faixa_valida: [mín, máx]</code>.</li>"
                 "<li><code>tracejado</code>: sinais com linha tracejada.</li>"
                 "<li><code>resumo</code>: sinais com mínimo e máximo no Resumo Excel.</li></ul>"),
}


def info_box(*paragraphs, aberto: bool = True) -> QtWidgets.QWidget:
    """Caixa 'Como funciona' (recolhível) no alto de cada aba de configuração."""
    body = "".join(p if p.lstrip().startswith(("<ul", "<ol")) else f"<p style='margin:2px 0'>{p}</p>"
                   for p in paragraphs)
    w = QtWidgets.QWidget()
    lay = QtWidgets.QVBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(2)
    btn = QtWidgets.QToolButton()
    btn.setText("Como funciona")
    btn.setCheckable(True)
    btn.setChecked(aberto)
    btn.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
    btn.setArrowType(QtCore.Qt.DownArrow if aberto else QtCore.Qt.RightArrow)
    btn.setStyleSheet("QToolButton { border: none; font-weight: bold; color: #1f5f99; }")
    btn.setToolTip("Mostrar ou esconder a explicação")
    lab = QtWidgets.QLabel(body)
    lab.setWordWrap(True)
    lab.setTextFormat(QtCore.Qt.RichText)
    lab.setStyleSheet("background:#eef5fb; border:1px solid #c9dcef; border-radius:4px; padding:6px;")
    lab.setVisible(aberto)

    def toggle(on):
        lab.setVisible(on)
        btn.setArrowType(QtCore.Qt.DownArrow if on else QtCore.Qt.RightArrow)
    btn.toggled.connect(toggle)
    lay.addWidget(btn)
    lay.addWidget(lab)
    w.label = lab
    return w


def _validate_file(name: str, data) -> list[str]:
    if not isinstance(data, dict):
        return ["o arquivo deve ser um dicionário YAML"]
    errs = []
    if name == "leitura":
        import re as _re
        from ..io import readers
        fontes = data.get("fontes_de_dados")
        if not isinstance(fontes, dict) or not fontes:
            errs.append("falta 'fontes_de_dados' (nome: {arquivo: ..., leitor: ...})")
        else:
            for k, f in fontes.items():
                if not isinstance(f, dict) or "arquivo" not in f:
                    errs.append(f"fontes_de_dados.{k}: precisa de 'arquivo'")
                    continue
                try:
                    _re.compile(str(f["arquivo"]))
                except _re.error as ex:
                    errs.append(f"fontes_de_dados.{k}.arquivo: expressão regular inválida ({ex})")
                lt = f.get("leitor")
                if lt and lt not in (*readers.LEITORES, "orion_erros", "ignorar"):
                    errs.append(f"fontes_de_dados.{k}.leitor: '{lt}' não existe (use "
                                f"{', '.join((*readers.LEITORES, 'orion_erros', 'ignorar'))})")
        sc = data.get("sincronizar")
        if sc is not None and not isinstance(sc, dict):
            errs.append("'sincronizar' deve ter sinais, janela_s e razao_pico_min")
    if name == "graficos":
        for i, p in enumerate(data.get("paineis") or [], 1):
            if not isinstance(p, dict) or not (p.get("titulo") or p.get("chave")):
                errs.append(f"paineis[{i}]: precisa de 'titulo'")
    if name == "signals" and not isinstance(data.get("signals"), dict):
        errs.append("falta a seção 'signals'")
    return errs


class YamlFileTab(QtWidgets.QWidget):
    saved = QtCore.Signal(str)

    def __init__(self, name: str, parent=None):
        super().__init__(parent)
        self.name = name
        title, descr, how = FILE_INFO[name]
        lay = QtWidgets.QVBoxLayout(self)
        lay.addWidget(info_box(f"<b>{html.escape(title)}</b> (<code>{name}.yaml</code>): {html.escape(descr)}", how,
                               "O arquivo também tem comentários (linhas com #) explicando cada campo."))
        self.lbl_path = QtWidgets.QLabel()
        self.lbl_path.setWordWrap(True)
        self.lbl_path.setStyleSheet("color:#555")
        lay.addWidget(self.lbl_path)
        self.edit = QtWidgets.QPlainTextEdit()
        self.edit.setFont(mono())
        self.edit.setLineWrapMode(QtWidgets.QPlainTextEdit.NoWrap)
        lay.addWidget(self.edit, 1)
        row = QtWidgets.QHBoxLayout()
        for txt, fn, tip in (
                ("💾 Salvar", self.save, "Confere e grava na pasta de configuração; passa a valer na hora"),
                ("Conferir", self.check, "Só confere se o texto é válido"),
                ("Restaurar o do app", self.restore, "Apaga a sua versão deste arquivo e volta à que vem com o app"),
                ("Abrir arquivo…", self.import_file, "Carrega um arquivo .yaml no editor (salve depois)"),
                ("Salvar como…", self.export_file, "Grava o texto do editor num arquivo .yaml")):
            b = QtWidgets.QPushButton(txt)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        self.msg = QtWidgets.QLabel()
        self.msg.setWordWrap(True)
        lay.addWidget(self.msg)
        self.load()

    def user_file(self) -> Path:
        return config.user_dir() / f"{self.name}.yaml"

    def load(self):
        uf = self.user_file()
        src = uf if uf.is_file() else config.PKG_CONFIG / f"{self.name}.yaml"
        self.edit.setPlainText(src.read_text(encoding="utf-8"))
        others = [str(d / f"{self.name}.yaml") for d in config.search_dirs()
                  if (d / f"{self.name}.yaml").is_file() and d / f"{self.name}.yaml" != uf]
        txt = (f"Sua versão: <code>{html.escape(str(uf))}</code>" if uf.is_file() else
               f"Mostrando o arquivo do app. Ao salvar, vai para <code>{html.escape(str(uf))}</code>.")
        if others:
            txt += "<br>Também lido: " + ", ".join(f"<code>{html.escape(o)}</code>" for o in others)
        self.lbl_path.setText(txt)
        self.msg.setText("")

    def _parse(self):
        try:
            data = yaml.safe_load(self.edit.toPlainText()) or {}
        except yaml.YAMLError as ex:
            mark = getattr(ex, "problem_mark", None)
            where = f" (linha {mark.line + 1})" if mark else ""
            self._err(f"YAML inválido{where}: {getattr(ex, 'problem', ex)}")
            return None
        errs = _validate_file(self.name, data)
        if errs:
            self._err("Problemas:<br>• " + "<br>• ".join(map(html.escape, errs)))
            return None
        return data

    def _err(self, txt):
        self.msg.setStyleSheet("color:#b00")
        self.msg.setText(txt)

    def _ok(self, txt):
        self.msg.setStyleSheet("color:#060")
        self.msg.setText(txt)

    def check(self):
        if self._parse() is not None:
            self._ok("Texto válido.")

    def save(self):
        if self._parse() is None:
            return
        f = config.user_dir(create=True) / f"{self.name}.yaml"
        f.write_text(self.edit.toPlainText(), encoding="utf-8")
        config.reload()
        self.load()
        self._ok(f"Salvo em {html.escape(str(f))}.")
        self.saved.emit(self.name)

    def restore(self):
        uf = self.user_file()
        if not uf.is_file():
            self.load()
            return
        r = QtWidgets.QMessageBox.question(self, "Restaurar", f"Apagar {uf} e voltar ao arquivo do app?")
        if r != QtWidgets.QMessageBox.Yes:
            return
        uf.unlink()
        config.reload()
        self.load()
        self.saved.emit(self.name)

    def import_file(self):
        f, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Abrir", "", "YAML (*.yaml *.yml)")
        if f:
            self.edit.setPlainText(Path(f).read_text(encoding="utf-8"))
            self.check()

    def export_file(self):
        f, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Salvar como", f"{self.name}.yaml", "YAML (*.yaml)")
        if f:
            Path(f).write_text(self.edit.toPlainText(), encoding="utf-8")


# ====================================================================== página
class ConfigPage(QtWidgets.QWidget):
    """Abas na ordem do caminho dos dados: leitura → sinais → perfis/verificações → gráficos."""
    profiles_saved = QtCore.Signal(str)
    file_saved = QtCore.Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.session = ProfileSession()
        lay = QtWidgets.QVBoxLayout(self)
        self.bar = ProfileBar(self.session)
        lay.addWidget(self.bar)
        self.tabs = QtWidgets.QTabWidget()
        self.perfis = PerfisTab(self.session)
        self.verif = VerificacoesTab(self.session)
        self.files = {}
        for name in ("leitura", "signals", "graficos"):
            t = YamlFileTab(name)
            t.saved.connect(self.file_saved.emit)
            self.files[name] = t
        self.tabs.addTab(self.files["leitura"], "1. Leitura de arquivos")
        self.tabs.addTab(self.files["signals"], "2. Sinais")
        self.tabs.addTab(self.perfis, "3. Perfis")
        self.tabs.addTab(self.verif, "4. Verificações")
        self.tabs.addTab(self.files["graficos"], "5. Gráficos")
        tips = [FILE_INFO["leitura"][1], FILE_INFO["signals"][1],
                "O que é um perfil, parâmetros (limites) e variáveis (expressões com nome)",
                "Criar, editar, testar e excluir regras; ler e escrever o YAML do perfil",
                FILE_INFO["graficos"][1]]
        for i, t in enumerate(tips):
            self.tabs.setTabToolTip(i, t)
        self.tabs.currentChanged.connect(self._tab)
        lay.addWidget(self.tabs, 1)
        self.bar.s.saved.connect(self.profiles_saved.emit)
        self.session.changed.emit()
        self._tab(0)

    def _tab(self, i):
        w = self.tabs.widget(i)
        self.bar.setVisible(w in (self.perfis, self.verif))

    @property
    def dirty(self) -> bool:
        return self.session.dirty

    def set_ensaio(self, e):
        self.verif.set_ensaio(e)

    def reload_all(self):
        self.bar.reload()
        for t in self.files.values():
            t.load()
