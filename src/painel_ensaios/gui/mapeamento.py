"""Aba Mapeamento: coluna original -> sinal canônico, com escala/offset e escopo."""
from __future__ import annotations

import html
import re

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from .. import mapping, schema

NAO = "(não mapear)"
IGN = "(ignorar)"
COR = {"usuário": QtGui.QColor("#eef7ee"), "automático": QtGui.QColor("white"),
       "não reconhecida": QtGui.QColor("#fff1d6"), "ignorada (usuário)": QtGui.QColor("#eeeeee"),
       "duplicada (descartada)": QtGui.QColor("#f4f4f4"), "texto": QtGui.QColor("#f4f4f4"),
       "tempo": QtGui.QColor("#f4f4f4")}
GRUPOS = ("atuadores", "vazao", "laco", "tanque", "bateria", "celulas", "eletrico", "ambiente", "outros")


class SignalCombo(QtWidgets.QComboBox):
    def __init__(self, current: str | None, ignored: bool):
        super().__init__()
        self.setEditable(True)
        self.setInsertPolicy(QtWidgets.QComboBox.NoInsert)
        self.addItem(NAO, None)
        self.addItem(IGN, "__ignorar__")
        for name, spec in sorted(schema.all_signals().items()):
            self.addItem(f"{name}  —  {spec.get('label', name)}", name)
        comp = self.completer()
        comp.setFilterMode(QtCore.Qt.MatchContains)
        comp.setCompletionMode(QtWidgets.QCompleter.PopupCompletion)
        if ignored:
            self.setCurrentIndex(1)
        elif current:
            i = self.findData(current)
            if i < 0:   # padrão BT/PT -> T_cell_NN etc.
                self.addItem(current, current)
                i = self.count() - 1
            self.setCurrentIndex(i)
        else:
            self.setCurrentIndex(0)

    def value(self):
        i = self.findText(self.currentText())
        if i >= 0:
            return self.itemData(i)
        txt = self.currentText().split("—")[0].strip()
        return txt or None


class MapeamentoTab(QtWidgets.QWidget):
    mapping_changed = QtCore.Signal()

    COLS = ["Fonte", "Coluna original", "Sinal no app", "Escala", "Offset", "Situação", "Escopo", "Faixa no ensaio"]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.ensaio = None
        self._orig: dict[int, tuple] = {}
        self._build()
        self.refresh_saved()

    def _build(self):
        lay = QtWidgets.QVBoxLayout(self)
        intro = QtWidgets.QLabel(
            "Aqui você decide como cada coluna dos arquivos vira um sinal do app. O reconhecimento automático usa "
            "os nomes conhecidos (aliases); o que você definir aqui tem prioridade. "
            "<b>valor = bruto × escala + offset</b>. O <b>escopo</b> diz para quais ensaios a mudança vale "
            "(padrão do nome: <code>*</code> = todos, <code>a01*</code>, <code>p03*</code>…).")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        top = QtWidgets.QHBoxLayout()
        self.lbl = QtWidgets.QLabel("<i>Abra um ensaio para ver as colunas.</i>")
        top.addWidget(self.lbl)
        top.addStretch(1)
        top.addWidget(QtWidgets.QLabel("Escopo das mudanças:"))
        self.ed_scope = QtWidgets.QLineEdit("*")
        self.ed_scope.setMaximumWidth(160)
        top.addWidget(self.ed_scope)
        self.btn_scope = QtWidgets.QToolButton(text="▾")
        self.scope_menu = QtWidgets.QMenu(self)
        self.btn_scope.setMenu(self.scope_menu)
        self.btn_scope.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        top.addWidget(self.btn_scope)
        lay.addLayout(top)

        self.filter = QtWidgets.QLineEdit(placeholderText="filtrar colunas…")
        self.filter.textChanged.connect(self._filter)
        self.only_unmapped = QtWidgets.QCheckBox("só não reconhecidas")
        self.only_unmapped.toggled.connect(lambda _: self._filter(self.filter.text()))
        fl = QtWidgets.QHBoxLayout()
        fl.addWidget(self.filter)
        fl.addWidget(self.only_unmapped)
        lay.addLayout(fl)

        self.table = QtWidgets.QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.verticalHeader().hide()
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(2, QtWidgets.QHeaderView.Stretch)
        for c in (0, 1, 3, 4, 5, 6, 7):
            hh.setSectionResizeMode(c, QtWidgets.QHeaderView.ResizeToContents)
        lay.addWidget(self.table, 3)

        bl = QtWidgets.QHBoxLayout()
        for txt, fn, tip in (
                ("💾 Salvar mudanças e recarregar", self.save, "Grava no mapeamento.yaml e lê o ensaio de novo"),
                ("Desfazer", self.reset, "Volta a tabela ao que está salvo"),
                ("Novo sinal…", self.new_signal, "Cria um sinal que não existe na lista (ex. uma pressão nova)"),
                ("Importar…", self.import_map, "Junta um arquivo de mapeamento (.yaml) ao seu"),
                ("Exportar…", self.export_map, "Salva o mapeamento num arquivo para compartilhar")):
            b = QtWidgets.QPushButton(txt)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            bl.addWidget(b)
        bl.addStretch(1)
        lay.addLayout(bl)

        box = QtWidgets.QGroupBox("Regras salvas (valem para todos os ensaios que casam com o escopo)")
        bl2 = QtWidgets.QVBoxLayout(box)
        self.saved = QtWidgets.QTableWidget(0, 7)
        self.saved.setHorizontalHeaderLabels(["Coluna", "Sinal", "Escopo", "Escala", "Offset", "Nota", ""])
        self.saved.verticalHeader().hide()
        self.saved.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        sh = self.saved.horizontalHeader()
        sh.setSectionResizeMode(5, QtWidgets.QHeaderView.Stretch)
        bl2.addWidget(self.saved)
        self.lbl_file = QtWidgets.QLabel()
        self.lbl_file.setStyleSheet("color:#555")
        bl2.addWidget(self.lbl_file)
        lay.addWidget(box, 2)

    # ------------------------------------------------------------------ dados
    def set_ensaio(self, e):
        self.ensaio = e
        self.table.setRowCount(0)
        self._orig = {}
        if e is None:
            return
        self.lbl.setText(f"<b>{html.escape(e.name)}</b>: {len(e.columns)} colunas em {len(e.sources)} arquivo(s)")
        self.scope_menu.clear()
        m = re.match(r"^([A-Za-z]+\d?)", e.name)
        opts = [("Todos os ensaios (*)", "*"), (f"Só este ensaio ({e.name})", e.name)]
        if m:
            opts.append((f"Mesma série ({m.group(1)}*)", f"{m.group(1)}*"))
        for txt, val in opts:
            self.scope_menu.addAction(txt, lambda v=val: self.ed_scope.setText(v))
        rows = e.columns
        self.table.setRowCount(len(rows))
        for i, c in enumerate(rows):
            ign = c["origem"].startswith("ignorada")
            sig = None if c["origem"] in ("não reconhecida", "texto", "tempo") else c["sinal"]
            vals = [c["fonte"], c["coluna"]]
            for col, v in enumerate(vals):
                it = QtWidgets.QTableWidgetItem(v)
                it.setFlags(it.flags() & ~QtCore.Qt.ItemIsEditable)
                self.table.setItem(i, col, it)
            combo = SignalCombo(sig, ign)
            if c["origem"] in ("texto", "tempo"):
                combo.setEnabled(False)
                combo.setToolTip("coluna de tempo ou de texto: usada na leitura")
            self.table.setCellWidget(i, 2, combo)
            for col, v in ((3, c.get("escala", 1.0)), (4, c.get("offset", 0.0))):
                self.table.setItem(i, col, QtWidgets.QTableWidgetItem(f"{v:g}"))
            rng = ""
            if sig and c["origem"] in ("usuário", "automático") and sig in e.df:
                v = e.df[sig].to_numpy(float)
                if np.isfinite(v).any():
                    rng = f"{np.nanmin(v):.3g} … {np.nanmax(v):.3g}"
            for col, v in ((5, c["origem"]), (6, c.get("escopo") or ""), (7, rng)):
                it = QtWidgets.QTableWidgetItem(v)
                it.setFlags(it.flags() & ~QtCore.Qt.ItemIsEditable)
                self.table.setItem(i, col, it)
            cor = COR.get(c["origem"], QtGui.QColor("white"))
            for col in (0, 1, 5, 6, 7):
                self.table.item(i, col).setBackground(cor)
            self._orig[i] = (("__ignorar__" if ign else sig), float(c.get("escala", 1.0)), float(c.get("offset", 0.0)))
        self._filter(self.filter.text())

    def _filter(self, txt):
        only = self.only_unmapped.isChecked()
        for i in range(self.table.rowCount()):
            text = " ".join(self.table.item(i, c).text() for c in (0, 1, 5))
            hide = txt.lower() not in text.lower() or (only and self.table.item(i, 5).text() != "não reconhecida")
            self.table.setRowHidden(i, hide)

    def _row_state(self, i):
        sig = self.table.cellWidget(i, 2).value()
        try:
            esc = float(self.table.item(i, 3).text().replace(",", "."))
            off = float(self.table.item(i, 4).text().replace(",", "."))
        except ValueError:
            raise ValueError(f"linha {i + 1}: escala/offset precisam ser números") from None
        return sig, esc, off

    def changed_rows(self):
        out = []
        for i in range(self.table.rowCount()):
            if not self.table.cellWidget(i, 2).isEnabled():
                continue
            st = self._row_state(i)
            if st != self._orig.get(i):
                out.append((i, *st))
        return out

    def save(self):
        if self.ensaio is None:
            return
        try:
            rows = self.changed_rows()
        except ValueError as ex:
            QtWidgets.QMessageBox.warning(self, "Mapeamento", str(ex))
            return
        if not rows:
            QtWidgets.QMessageBox.information(self, "Mapeamento", "Nenhuma mudança na tabela.")
            return
        scope = self.ed_scope.text().strip() or "*"
        known = set(schema.all_signals())
        doc = mapping.load_user()
        for i, sig, esc, off in rows:
            col = self.table.item(i, 1).text()
            if sig is None:
                # "não mapear": remove a regra do usuário (se houver) para este escopo
                old_scope = self.table.item(i, 6).text() or scope
                if not mapping.remove(doc, col, old_scope):
                    mapping.upsert(doc, mapping.MapRule(col, ignorar=True, escopo=scope,
                                                        nota="desmapeada no app"))
                continue
            if sig == "__ignorar__":
                mapping.upsert(doc, mapping.MapRule(col, ignorar=True, escopo=scope))
                continue
            if sig not in known and not re.fullmatch(r"T_(cell|plate)_\d+", sig):
                if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", sig):
                    QtWidgets.QMessageBox.warning(self, "Mapeamento", f"Nome de sinal inválido: {sig}")
                    return
                doc.sinais.setdefault(sig, {"label": sig, "unit": "", "group": "outros"})
            mapping.upsert(doc, mapping.MapRule(col, sig, escopo=scope, escala=esc, offset=off))
        f = mapping.save_user(doc)
        self.refresh_saved()
        self.mapping_changed.emit()
        self.lbl_file.setText(f"Salvo em {f}. O ensaio está sendo lido de novo.")

    def reset(self):
        self.set_ensaio(self.ensaio)

    def new_signal(self):
        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle("Novo sinal")
        form = QtWidgets.QFormLayout(dlg)
        ed_name = QtWidgets.QLineEdit(placeholderText="ex. p_tanque_bar (sem espaços)")
        ed_label = QtWidgets.QLineEdit(placeholderText="ex. Pressão no tanque")
        ed_unit = QtWidgets.QLineEdit(placeholderText="ex. bar, °C, L/min")
        cmb = QtWidgets.QComboBox()
        cmb.addItems(GRUPOS)
        cmb.setCurrentText("outros")
        form.addRow("Nome:", ed_name)
        form.addRow("Descrição:", ed_label)
        form.addRow("Unidade:", ed_unit)
        form.addRow("Grupo:", cmb)
        form.addRow(QtWidgets.QLabel("<small>Temperaturas: comece o nome com <code>T_</code> para entrarem "
                                     "nas regras de temperatura.</small>"))
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        form.addRow(bb)
        if dlg.exec() != QtWidgets.QDialog.Accepted:
            return
        name = ed_name.text().strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            QtWidgets.QMessageBox.warning(self, "Novo sinal", "Use só letras, números e _ (sem espaços).")
            return
        if name in schema.all_signals():
            QtWidgets.QMessageBox.warning(self, "Novo sinal", "Esse sinal já existe.")
            return
        doc = mapping.load_user()
        doc.sinais[name] = {"label": ed_label.text().strip() or name, "unit": ed_unit.text().strip(),
                            "group": cmb.currentText()}
        mapping.save_user(doc)
        self.refresh_saved()
        # recria os combos com o sinal novo, mantendo o que foi escolhido
        keep = {}
        for i in range(self.table.rowCount()):
            keep[i] = self.table.cellWidget(i, 2).value()
        for i, v in keep.items():
            ign = v == "__ignorar__"
            c = SignalCombo(None if ign else v, ign)
            c.setEnabled(self.table.cellWidget(i, 2).isEnabled())
            self.table.setCellWidget(i, 2, c)
        self.lbl_file.setText(f"Sinal '{name}' criado. Escolha-o na coluna 'Sinal no app' e salve.")

    def refresh_saved(self):
        doc = mapping.load_user()
        self.saved.setRowCount(len(doc.colunas))
        for i, r in enumerate(doc.colunas):
            vals = [r.coluna, "(ignorar)" if r.ignorar else (r.sinal or ""), r.escopo, f"{r.escala:g}",
                    f"{r.offset:g}", r.nota]
            for c, v in enumerate(vals):
                self.saved.setItem(i, c, QtWidgets.QTableWidgetItem(v))
            b = QtWidgets.QPushButton("Remover")
            b.clicked.connect(lambda _=False, col=r.coluna, sc=r.escopo: self._remove(col, sc))
            self.saved.setCellWidget(i, 6, b)
        self.saved.resizeColumnsToContents()
        n_sig = len(doc.sinais)
        self.lbl_file.setText(f"Arquivo: {mapping.user_file()}  ·  {len(doc.colunas)} regra(s), "
                              f"{n_sig} sinal(is) novo(s)")

    def _remove(self, col, scope):
        doc = mapping.load_user()
        if mapping.remove(doc, col, scope):
            mapping.save_user(doc)
            self.refresh_saved()
            self.mapping_changed.emit()

    def import_map(self):
        f, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Importar mapeamento", "", "Mapeamento (*.yaml *.yml)")
        if not f:
            return
        try:
            path, n = mapping.import_file(f)
        except Exception as ex:  # noqa: BLE001
            QtWidgets.QMessageBox.warning(self, "Importar mapeamento", str(ex))
            return
        self.refresh_saved()
        self.mapping_changed.emit()
        self.lbl_file.setText(f"{n} regra(s) importada(s) para {path}.")

    def export_map(self):
        f, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Exportar mapeamento", "mapeamento.yaml",
                                                     "Mapeamento (*.yaml)")
        if f:
            mapping.export(f, mapping.load_user())
            self.lbl_file.setText(f"Mapeamento exportado para {f}.")
