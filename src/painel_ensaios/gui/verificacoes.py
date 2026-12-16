"""Aba Verificações: perfis, regras do programa e regras criadas no app."""
from __future__ import annotations

import copy
import html

import yaml
from PySide6 import QtCore, QtGui, QtWidgets

from .. import checks, config, expr, profiles, schema, userrules

FAMILIAS = ("labview", "legacy", "logger", "hil")
COR_ORIGEM = {"programa": QtGui.QColor("#f4f6f8"), "usuario": QtGui.QColor("#eef7ee")}


def _dump(v) -> str:
    if v is None:
        return ""
    return yaml.safe_dump(v, default_flow_style=True, allow_unicode=True, width=10_000).strip().removesuffix("...").strip()


def _get_path(d: dict, dotted: str):
    cur = d
    for k in dotted.split("."):
        if not isinstance(cur, dict) or k not in cur:
            return None
        cur = cur[k]
    return cur


def _set_path(d: dict, dotted: str, value):
    keys = dotted.split(".")
    cur = d
    for k in keys[:-1]:
        cur = cur.setdefault(k, {})
    cur[keys[-1]] = value


def _del_path(d: dict, dotted: str):
    keys = dotted.split(".")
    cur = d
    for k in keys[:-1]:
        if k not in cur:
            return
        cur = cur[k]
    cur.pop(keys[-1], None)


class ExprEdit(QtWidgets.QLineEdit):
    """Campo de expressão: avisa o dono quando recebe o foco (para inserir sinais)."""
    focused = QtCore.Signal(object)

    def focusInEvent(self, ev):
        self.focused.emit(self)
        super().focusInEvent(ev)


class VerificacoesTab(QtWidgets.QWidget):
    profiles_changed = QtCore.Signal(str)        # nome do perfil salvo

    def __init__(self, parent=None):
        super().__init__(parent)
        self.prof: profiles.Profile | None = None
        self.dirty = False
        self.ensaio = None
        self.smooth_s = 30.0
        self._editing: tuple[str, str] | None = None     # ("programa"|"usuario", código)
        self._widgets: dict = {}
        self._last_expr: QtWidgets.QLineEdit | None = None
        self._build()
        self.reload_profiles()

    # ------------------------------------------------------------------ interface
    def _build(self):
        lay = QtWidgets.QVBoxLayout(self)
        top = QtWidgets.QHBoxLayout()
        top.addWidget(QtWidgets.QLabel("<b>Perfil em edição:</b>"))
        self.cmb = QtWidgets.QComboBox()
        self.cmb.setMinimumWidth(220)
        self.cmb.activated.connect(self._on_pick)
        top.addWidget(self.cmb)
        for txt, fn, tip in (
                ("Duplicar", self.duplicate, "Cria um perfil novo a partir deste"),
                ("Importar…", self.import_profile, "Importa um perfil (.yaml) de outra pessoa"),
                ("Exportar…", self.export_profile, "Salva este perfil num arquivo .yaml para compartilhar"),
                ("Excluir", self.delete_profile, "Apaga o perfil da pasta de configuração"),
                ("💾 Salvar", self.save, "Grava o perfil na pasta de configuração")):
            b = QtWidgets.QPushButton(txt)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            top.addWidget(b)
            if txt == "💾 Salvar":
                self.btn_save = b
        top.addStretch(1)
        lay.addLayout(top)
        self.lbl_path = QtWidgets.QLabel()
        self.lbl_path.setWordWrap(True)
        self.lbl_path.setStyleSheet("color:#555")
        lay.addWidget(self.lbl_path)

        box = QtWidgets.QGroupBox("Quando usar este perfil")
        form = QtWidgets.QFormLayout(box)
        self.ed_nome = QtWidgets.QLineEdit()
        self.ed_desc = QtWidgets.QLineEdit()
        self.ed_ens = QtWidgets.QLineEdit(placeholderText="* = todos; ex. a03*, HIL*")
        self.ed_tipos = QtWidgets.QLineEdit(placeholderText="vazio = todos; ex. labview, hil")
        self.ed_prio = QtWidgets.QDoubleSpinBox(minimum=-100, maximum=100, decimals=0)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(self.ed_ens, 2)
        row.addWidget(QtWidgets.QLabel("Tipos:"))
        row.addWidget(self.ed_tipos, 1)
        row.addWidget(QtWidgets.QLabel("Prioridade:"))
        row.addWidget(self.ed_prio)
        form.addRow("Nome:", self.ed_nome)
        form.addRow("Descrição:", self.ed_desc)
        form.addRow("Nomes de ensaio:", row)
        for w in (self.ed_nome, self.ed_desc, self.ed_ens, self.ed_tipos):
            w.textEdited.connect(self._props_changed)
        self.ed_prio.valueChanged.connect(self._props_changed)
        lay.addWidget(box)

        split = QtWidgets.QSplitter()
        left = QtWidgets.QWidget()
        ll = QtWidgets.QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        self.table = QtWidgets.QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["Ativa", "Código", "Nome", "Origem", "Nível", "No ensaio aberto"])
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().hide()
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(2, QtWidgets.QHeaderView.Stretch)
        for c in (0, 1, 3, 4, 5):
            hh.setSectionResizeMode(c, QtWidgets.QHeaderView.ResizeToContents)
        self.table.itemSelectionChanged.connect(self._on_select)
        self.table.itemChanged.connect(self._on_check)
        ll.addWidget(self.table)
        bl = QtWidgets.QHBoxLayout()
        self.btn_new = QtWidgets.QPushButton("➕ Nova regra")
        menu = QtWidgets.QMenu(self)
        for tipo, spec in userrules.TIPOS.items():
            menu.addAction(spec["titulo"], lambda t=tipo: self.new_rule(t))
        self.btn_new.setMenu(menu)
        b_del = QtWidgets.QPushButton("Excluir regra")
        b_del.clicked.connect(self.delete_rule)
        b_all = QtWidgets.QPushButton("▶ Testar todas no ensaio aberto")
        b_all.clicked.connect(self.test_all)
        for b in (self.btn_new, b_del, b_all):
            bl.addWidget(b)
        bl.addStretch(1)
        ll.addLayout(bl)
        split.addWidget(left)

        right = QtWidgets.QWidget()
        rl = QtWidgets.QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        self.editor_title = QtWidgets.QLabel("<b>Regra</b>")
        rl.addWidget(self.editor_title)
        self.scroll = QtWidgets.QScrollArea()
        self.scroll.setWidgetResizable(True)
        rl.addWidget(self.scroll, 4)
        eb = QtWidgets.QHBoxLayout()
        self.btn_apply = QtWidgets.QPushButton("✔ Aplicar mudanças da regra")
        self.btn_apply.clicked.connect(self.apply_rule)
        self.btn_test = QtWidgets.QPushButton("▶ Testar no ensaio aberto")
        self.btn_test.clicked.connect(self.test_current)
        eb.addWidget(self.btn_apply)
        eb.addWidget(self.btn_test)
        eb.addStretch(1)
        rl.addLayout(eb)
        self.result = QtWidgets.QTextBrowser()
        self.result.setMaximumHeight(170)
        rl.addWidget(self.result, 1)
        sig_box = QtWidgets.QGroupBox("Sinais do ensaio aberto (duplo clique insere na expressão)")
        sl = QtWidgets.QVBoxLayout(sig_box)
        self.sig_filter = QtWidgets.QLineEdit(placeholderText="filtrar…")
        self.sig_list = QtWidgets.QListWidget()
        self.sig_list.itemDoubleClicked.connect(self._insert_signal)
        self.sig_filter.textChanged.connect(self._filter_signals)
        sl.addWidget(self.sig_filter)
        sl.addWidget(self.sig_list)
        rl.addWidget(sig_box, 2)
        rl.setStretch(rl.indexOf(self.result), 1)
        split.addWidget(right)
        split.setSizes([620, 520])
        lay.addWidget(split, 1)
        self._show_empty_editor()

    # ------------------------------------------------------------------ perfis
    def reload_profiles(self, select: str | None = None):
        cur = select or (self.prof.nome if self.prof else "Padrão")
        self.cmb.blockSignals(True)
        self.cmb.clear()
        self._all = profiles.list_profiles()
        for p in self._all:
            txt = p.nome + ("  (do app)" if p.builtin else "") + ("  ⚠" if p.erros else "")
            self.cmb.addItem(txt, p.nome)
        i = max(0, self.cmb.findData(cur))
        self.cmb.setCurrentIndex(i)
        self.cmb.blockSignals(False)
        if self._all:
            self._load(self._all[i])

    def _load(self, p: profiles.Profile):
        self.prof = profiles.Profile(copy.deepcopy(p.data), p.path, p.builtin, list(p.erros))
        self.prof.data.setdefault("regras", [])
        self.dirty = False
        self._fill_props()
        self._fill_table()
        self._show_empty_editor()
        self._update_path()

    def _update_path(self):
        p = self.prof
        if p.builtin:
            txt = ("Perfil que vem com o app (somente leitura). Ao salvar, é criada uma cópia na pasta de "
                   f"configuração: {profiles.user_dir()}")
        elif p.path:
            txt = f"Arquivo: {p.path}"
        else:
            txt = f"Perfil novo, ainda não salvo (vai para {profiles.user_dir()})"
        if p.erros:
            txt += "<br><span style='color:#b00'>Problemas: " + html.escape("; ".join(p.erros)) + "</span>"
        if self.dirty:
            txt += "  <b style='color:#c60'>• mudanças não salvas</b>"
        self.lbl_path.setText(txt)

    def _mark_dirty(self):
        self.dirty = True
        self._update_path()

    def _fill_props(self):
        d = self.prof.data
        ap = d.get("aplica_a") or {}
        self.ed_nome.setText(self.prof.nome)
        self.ed_desc.setText(self.prof.descricao)
        self.ed_ens.setText(", ".join(map(str, ap.get("ensaios") or ["*"])))
        self.ed_tipos.setText(", ".join(map(str, ap.get("tipos") or [])))
        self.ed_prio.blockSignals(True)
        self.ed_prio.setValue(self.prof.prioridade)
        self.ed_prio.blockSignals(False)

    def _props_changed(self, *_):
        d = self.prof.data
        d["nome"] = self.ed_nome.text().strip()
        d["descricao"] = self.ed_desc.text().strip()
        d["aplica_a"] = {"ensaios": _split(self.ed_ens.text()) or ["*"], "tipos": _split(self.ed_tipos.text())}
        d["prioridade"] = int(self.ed_prio.value())
        self._mark_dirty()

    def _confirm_discard(self) -> bool:
        if not self.dirty:
            return True
        r = QtWidgets.QMessageBox.question(self, "Mudanças não salvas",
                                           f"O perfil '{self.prof.nome}' tem mudanças não salvas. Descartar?")
        return r == QtWidgets.QMessageBox.Yes

    def _on_pick(self, i):
        if not self._confirm_discard():
            self.cmb.setCurrentIndex(max(0, self.cmb.findData(self.prof.nome)))
            return
        self._load(self._all[i])

    def duplicate(self):
        nome, ok = QtWidgets.QInputDialog.getText(self, "Novo perfil", "Nome do novo perfil:",
                                                  text=f"{self.prof.nome} (cópia)")
        if not ok or not nome.strip():
            return
        if profiles.get(nome.strip()) is not None:
            QtWidgets.QMessageBox.warning(self, "Novo perfil", "Já existe um perfil com esse nome.")
            return
        new = self.prof.copy(nome.strip())
        self.prof = new
        self.dirty = True
        self._fill_props()
        self._fill_table()
        self.cmb.blockSignals(True)
        self.cmb.addItem(nome.strip() + "  (novo)", nome.strip())
        self.cmb.setCurrentIndex(self.cmb.count() - 1)
        self.cmb.blockSignals(False)
        self._all.append(new)
        self._update_path()

    def save(self):
        if self._editing:
            if not self.apply_rule(quiet=True):
                return
        try:
            path = profiles.save(self.prof)
        except ValueError as ex:
            QtWidgets.QMessageBox.warning(self, "Salvar perfil", f"O perfil tem problemas:\n{ex}")
            return
        self.dirty = False
        nome = self.prof.nome
        self.reload_profiles(select=nome)
        self.profiles_changed.emit(nome)
        self.result.setHtml(f"Perfil salvo em <code>{html.escape(str(path))}</code>.")

    def import_profile(self):
        f, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Importar perfil", "", "Perfil (*.yaml *.yml)")
        if not f:
            return
        try:
            p = profiles.import_file(f)
        except Exception as ex:  # noqa: BLE001
            QtWidgets.QMessageBox.warning(self, "Importar perfil", str(ex))
            return
        self.dirty = False
        self.reload_profiles(select=p.nome)
        self.profiles_changed.emit(p.nome)

    def export_profile(self):
        f, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Exportar perfil", f"{profiles.slug(self.prof.nome)}.yaml",
                                                     "Perfil (*.yaml)")
        if f:
            profiles.export(self.prof, f)
            self.result.setHtml(f"Perfil exportado para <code>{html.escape(f)}</code>.")

    def delete_profile(self):
        p = self.prof
        if p.builtin:
            QtWidgets.QMessageBox.information(self, "Excluir", "O perfil Padrão vem com o app e não pode ser apagado.")
            return
        if p.path is None:
            self.dirty = False
            self.reload_profiles(select="Padrão")
            return
        r = QtWidgets.QMessageBox.question(self, "Excluir perfil", f"Apagar o arquivo {p.path}?")
        if r != QtWidgets.QMessageBox.Yes:
            return
        profiles.delete(p)
        self.dirty = False
        self.reload_profiles(select="Padrão")
        self.profiles_changed.emit("")

    # ------------------------------------------------------------------ tabela de regras
    def _rows(self):
        out = []
        for code, nome, desc, lims in checks.builtin_rules():
            st = self.prof.builtin_setting(code)
            out.append(("programa", code, nome, st.get("ativa", True) is not False, st.get("nivel") or "do programa"))
        for r in self.prof.regras:
            out.append(("usuario", str(r.get("id")), str(r.get("nome", "")), r.get("ativa", True) is not False,
                        r.get("nivel", "aviso")))
        return out

    def _fill_table(self, keep: tuple | None = None):
        self.table.blockSignals(True)
        rows = self._rows()
        self.table.setRowCount(len(rows))
        for i, (orig, code, nome, ativa, nivel) in enumerate(rows):
            chk = QtWidgets.QTableWidgetItem()
            chk.setFlags(QtCore.Qt.ItemIsUserCheckable | QtCore.Qt.ItemIsEnabled | QtCore.Qt.ItemIsSelectable)
            chk.setCheckState(QtCore.Qt.Checked if ativa else QtCore.Qt.Unchecked)
            chk.setData(QtCore.Qt.UserRole, (orig, code))
            self.table.setItem(i, 0, chk)
            for c, v in enumerate([code, nome, "programa" if orig == "programa" else "criada no app", nivel, ""], 1):
                it = QtWidgets.QTableWidgetItem(v)
                it.setBackground(COR_ORIGEM[orig])
                self.table.setItem(i, c, it)
        self.table.blockSignals(False)
        if keep:
            self._select_key(keep)

    def _select_key(self, key):
        self.table.blockSignals(True)
        for i in range(self.table.rowCount()):
            if self.table.item(i, 0).data(QtCore.Qt.UserRole) == key:
                self.table.selectRow(i)
        self.table.blockSignals(False)

    def _key_at(self, row):
        return self.table.item(row, 0).data(QtCore.Qt.UserRole)

    def _user_rule(self, code) -> dict | None:
        return next((r for r in self.prof.regras if str(r.get("id")) == code), None)

    def _on_check(self, item):
        if item.column() != 0:
            return
        orig, code = item.data(QtCore.Qt.UserRole)
        on = item.checkState() == QtCore.Qt.Checked
        if orig == "programa":
            st = dict(self.prof.builtin_setting(code))
            if on:
                st.pop("ativa", None)
            else:
                st["ativa"] = False
            if st:
                self.prof.embutidas[code] = st
            else:
                self.prof.embutidas.pop(code, None)
        else:
            r = self._user_rule(code)
            if r is not None:
                r["ativa"] = on
        if self._editing == (orig, code) and "ativa" in self._widgets:
            self._widgets["ativa"].setChecked(on)
        self._mark_dirty()

    def _on_select(self):
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return
        key = self._key_at(rows[0].row())
        if key == self._editing:
            return
        if self._editing and not self.apply_rule(quiet=True):
            self._select_key(self._editing)
            return
        self._select_key(key)
        self._open_editor(*key)

    # ------------------------------------------------------------------ editor
    def _clear_editor(self):
        old = self.scroll.takeWidget()
        if old is not None:
            old.hide()
            old.deleteLater()
        self._last_expr = None
        box = QtWidgets.QWidget()
        self.editor_lay = QtWidgets.QVBoxLayout(box)
        self.scroll.setWidget(box)
        self._widgets = {}

    def _show_empty_editor(self):
        self._clear_editor()
        self._editing = None
        self.editor_title.setText("<b>Regra</b>")
        lab = QtWidgets.QLabel("Escolha uma regra na lista para ver e mudar os limites, ou crie uma com "
                               "<b>➕ Nova regra</b>.<br><br>Regras <i>do programa</i> têm a lógica fixa, mas os "
                               "limites e o nível podem ser mudados aqui. Regras <i>criadas no app</i> são "
                               "montadas com expressões (veja a aba Ajuda).")
        lab.setWordWrap(True)
        self.editor_lay.addWidget(lab)
        self.editor_lay.addStretch(1)
        self.btn_apply.setEnabled(False)
        self.btn_test.setEnabled(False)

    def _open_editor(self, orig, code):
        self._clear_editor()
        self._editing = (orig, code)
        self.btn_apply.setEnabled(True)
        self.btn_test.setEnabled(True)
        form = QtWidgets.QFormLayout()
        form.setFieldGrowthPolicy(QtWidgets.QFormLayout.AllNonFixedFieldsGrow)
        if orig == "programa":
            info = next(b for b in checks.builtin_rules() if b[0] == code)
            _, nome, desc, lims = info
            self.editor_title.setText(f"<b>{code} · {html.escape(nome)}</b> (regra do programa)")
            d = QtWidgets.QLabel(desc)
            d.setWordWrap(True)
            self.editor_lay.addWidget(d)
            st = self.prof.builtin_setting(code)
            chk = QtWidgets.QCheckBox("Ativa")
            chk.setChecked(st.get("ativa", True) is not False)
            form.addRow(chk)
            self._widgets["ativa"] = chk
            cmb = QtWidgets.QComboBox()
            cmb.addItems(["do programa", "erro", "aviso", "info"])
            cmb.setCurrentText(st.get("nivel") or "do programa")
            cmb.setToolTip("Força o nível de todos os alertas desta regra")
            form.addRow("Nível:", cmb)
            self._widgets["nivel"] = cmb
            limits = self.prof.limits()
            base = config.load("rules")
            for key in lims:
                if key == "sinais_esperados":
                    exp = self.prof.data.get("sinais_esperados") or checks.EXPECTED
                    for fam in FAMILIAS:
                        ed = QtWidgets.QLineEdit(", ".join(exp.get(fam, [])))
                        ed.setToolTip("Sinais canônicos separados por vírgula")
                        form.addRow(f"Esperados ({fam}):", ed)
                        self._widgets[f"esp:{fam}"] = ed
                    continue
                ed = QtWidgets.QLineEdit(_dump(_get_path(limits, key)))
                changed = _get_path(self.prof.data.get("limites") or {}, key) is not None
                ed.setToolTip(f"Valor original (rules.yaml): {_dump(_get_path(base, key))}")
                lab = key.split(".")[-1] + (" *" if changed else "")
                form.addRow(lab + ":", ed)
                self._widgets[f"lim:{key}"] = ed
            if lims:
                note = QtWidgets.QLabel("<small>* = mudado neste perfil. Passe o mouse para ver o valor original. "
                                        "Listas: [0.6, 1.4]. Apague o texto para voltar ao original.</small>")
                note.setWordWrap(True)
                self.editor_lay.addLayout(form)
                self.editor_lay.addWidget(note)
            else:
                self.editor_lay.addLayout(form)
                self.editor_lay.addWidget(QtWidgets.QLabel("<small>Esta regra não tem limites ajustáveis.</small>"))
        else:
            r = self._user_rule(code) or {}
            tipo = r.get("tipo", "faixa")
            spec = userrules.TIPOS.get(tipo, {"titulo": tipo, "descricao": ""})
            self.editor_title.setText(f"<b>{html.escape(code)} · {html.escape(spec['titulo'])}</b> (criada no app)")
            d = QtWidgets.QLabel(spec["descricao"])
            d.setWordWrap(True)
            self.editor_lay.addWidget(d)
            chk = QtWidgets.QCheckBox("Ativa")
            chk.setChecked(r.get("ativa", True) is not False)
            form.addRow(chk)
            self._widgets["ativa"] = chk
            for key, lab, kind, req, ajuda in userrules.fields(tipo) if tipo in userrules.TIPOS else []:
                v = r.get(key)
                if isinstance(kind, tuple):
                    w = QtWidgets.QComboBox()
                    w.addItems(list(kind))
                    if v in kind:
                        w.setCurrentText(str(v))
                elif kind == "expr":
                    w = ExprEdit("" if v is None else str(v))
                    w.focused.connect(self._set_last_expr)
                    w.setFont(QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.FixedFont))
                elif kind == "lista":
                    w = QtWidgets.QLineEdit(", ".join(map(str, v or [])))
                else:
                    w = QtWidgets.QLineEdit("" if v is None else (f"{v:g}" if isinstance(v, float) else str(v)))
                w.setToolTip(ajuda)
                if hasattr(w, "setPlaceholderText") and ajuda:
                    w.setPlaceholderText(ajuda)
                form.addRow(lab + (" *" if req else "") + ":", w)
                self._widgets[f"f:{key}"] = (w, kind)
            self.editor_lay.addLayout(form)
        self.lbl_err = QtWidgets.QLabel()
        self.lbl_err.setStyleSheet("color:#b00")
        self.lbl_err.setWordWrap(True)
        self.editor_lay.addWidget(self.lbl_err)
        self.editor_lay.addStretch(1)

    def _collect_user_rule(self) -> dict:
        orig, code = self._editing
        r = dict(self._user_rule(code) or {})
        r["ativa"] = self._widgets["ativa"].isChecked()
        for k, val in self._widgets.items():
            if not k.startswith("f:"):
                continue
            key = k[2:]
            w, kind = val
            if isinstance(kind, tuple):
                r[key] = w.currentText()
                continue
            txt = w.text().strip()
            if kind == "num":
                if not txt:
                    r.pop(key, None)
                    continue
                try:
                    num = float(txt.replace(",", "."))
                    r[key] = int(num) if num.is_integer() else num
                except ValueError:
                    r[key] = txt
            elif kind == "lista":
                lst = _split(txt)
                if lst:
                    r[key] = lst
                else:
                    r.pop(key, None)
            else:
                if txt:
                    r[key] = txt
                else:
                    r.pop(key, None)
        return r

    def apply_rule(self, quiet=False) -> bool:
        if not self._editing:
            return True
        orig, code = self._editing
        before = copy.deepcopy(self.prof.data)
        if orig == "programa":
            st = {}
            if not self._widgets["ativa"].isChecked():
                st["ativa"] = False
            nv = self._widgets["nivel"].currentText()
            if nv != "do programa":
                st["nivel"] = nv
            if st:
                self.prof.embutidas[code] = st
            else:
                self.prof.embutidas.pop(code, None)
            lim = copy.deepcopy(self.prof.data.get("limites") or {})
            base = config.load("rules")
            esp = {}
            for k, w in self._widgets.items():
                if k.startswith("lim:"):
                    key, txt = k[4:], w.text().strip()
                    if not txt:
                        _del_path(lim, key)
                        continue
                    try:
                        v = yaml.safe_load(txt.replace(";", ","))
                    except yaml.YAMLError as ex:
                        self.lbl_err.setText(f"{key}: valor inválido ({ex.problem})")
                        return False
                    if v == _get_path(base, key):
                        _del_path(lim, key)
                    else:
                        _set_path(lim, key, v)
                elif k.startswith("esp:"):
                    esp[k[4:]] = _split(w.text())
            for sec in list(lim):
                if isinstance(lim[sec], dict) and not lim[sec]:
                    lim.pop(sec)
            if lim or "limites" in self.prof.data:
                self.prof.data["limites"] = lim
            cur_esp = self.prof.data.get("sinais_esperados") or checks.EXPECTED
            if esp and any(esp[f] != list(cur_esp.get(f, [])) for f in esp):
                self.prof.data["sinais_esperados"] = esp
        else:
            r = self._collect_user_rule()
            errs = userrules.validate(r)
            if errs:
                self.lbl_err.setText("Corrija antes de aplicar:<br>• " + "<br>• ".join(map(html.escape, errs)))
                return False
            new_id = str(r.get("id"))
            if new_id != code and self._user_rule(new_id) is not None:
                self.lbl_err.setText(f"Já existe uma regra com o código {html.escape(new_id)}.")
                return False
            for i, old in enumerate(self.prof.regras):
                if str(old.get("id")) == code:
                    self.prof.regras[i] = r
            code = new_id
            self._editing = (orig, code)
        self.lbl_err.setText("")
        if self.prof.data == before:
            return True
        self._mark_dirty()
        self._fill_table(keep=(orig, code))
        if not quiet:
            self.result.setHtml("Mudança aplicada ao perfil em edição. Use <b>💾 Salvar</b> para gravar.")
        return True

    def new_rule(self, tipo):
        if not self.apply_rule(quiet=True):
            return
        rid = profiles.next_rule_id(self.prof)
        self.prof.regras.append(userrules.new_rule(tipo, rid))
        self._mark_dirty()
        self._editing = None
        self._fill_table(keep=("usuario", rid))
        self._open_editor("usuario", rid)

    def delete_rule(self):
        if not self._editing:
            return
        orig, code = self._editing
        if orig == "programa":
            QtWidgets.QMessageBox.information(self, "Excluir regra",
                                              "Regras do programa não podem ser excluídas; desmarque 'Ativa'.")
            return
        self.prof.data["regras"] = [r for r in self.prof.regras if str(r.get("id")) != code]
        self._mark_dirty()
        self._fill_table()
        self._show_empty_editor()

    # ------------------------------------------------------------------ teste no ensaio aberto
    def set_ensaio(self, e, smooth_s: float):
        self.ensaio, self.smooth_s = e, smooth_s
        self.sig_list.clear()
        if e is None:
            return
        names = [c for c in e.df.columns if c != "t_s"]
        if schema.cell_columns(e.df):
            names += ["T_cell_max", "T_cell_min", "T_cell_mean"]
        names += ["t", "t_min", "P_aquecedor_esperada"]
        try:
            names += [f"Q_{k}" for k in checks.make_context(e, self.prof, smooth_s).elements]
        except Exception:  # noqa: BLE001
            pass
        for n in names:
            info = schema.signal_info(n)
            it = QtWidgets.QListWidgetItem(f"{n}   —   {info.label} [{info.unit}]" if info.label != n else n)
            it.setData(QtCore.Qt.UserRole, n)
            self.sig_list.addItem(it)
        for i in range(self.table.rowCount()):
            self.table.item(i, 5).setText("")

    def _filter_signals(self, txt):
        for i in range(self.sig_list.count()):
            it = self.sig_list.item(i)
            it.setHidden(txt.lower() not in it.text().lower())

    def _set_last_expr(self, w):
        self._last_expr = w

    def _insert_signal(self, item):
        w = self._last_expr
        if w is None or not w.isVisible():
            QtWidgets.QApplication.clipboard().setText(item.data(QtCore.Qt.UserRole))
            self.result.setHtml("Nome copiado. Clique num campo de expressão para inserir direto.")
            return
        w.insert(item.data(QtCore.Qt.UserRole))
        w.setFocus()

    def _run_key(self, ctx, orig, code, ev):
        if orig == "programa":
            fn = next(f for c, n, f in checks._RULES if c == code)
            nome = next(n for c, n, f in checks._RULES if c == code)
            return checks.run_one(ctx, fn, code, nome, self.prof.builtin_setting(code).get("nivel"))
        r = self._user_rule(code)
        return checks.run_user_rule(ctx, r, ev)

    def _result_cell(self, key, run):
        for i in range(self.table.rowCount()):
            if self.table.item(i, 0).data(QtCore.Qt.UserRole) == key:
                txt = ("não avaliada" if not run.avaliada else
                       "ok" if not run.alertas else f"{len(run.alertas)} alerta(s)")
                it = self.table.item(i, 5)
                it.setText(txt)
                it.setToolTip(run.motivo or "")

    def _need_ensaio(self) -> bool:
        if self.ensaio is None:
            self.result.setHtml("Abra um ensaio (lista à esquerda) para testar.")
            return False
        return True

    def test_current(self):
        if not self._editing or not self._need_ensaio():
            return
        if not self.apply_rule(quiet=True):
            return
        orig, code = self._editing
        try:
            ctx = checks.make_context(self.ensaio, self.prof, self.smooth_s)
            ev = expr.Evaluator(self.ensaio, ctx.elements, ctx.cfg_thermal)
            run = self._run_key(ctx, orig, code, ev)
        except Exception as ex:  # noqa: BLE001
            self.result.setHtml(f"<b>Falha:</b> {html.escape(str(ex))}")
            return
        self._result_cell((orig, code), run)
        self.result.setHtml(_run_html(self.ensaio.name, run))

    def test_all(self):
        if not self._need_ensaio():
            return
        if not self.apply_rule(quiet=True):
            return
        ctx = checks.make_context(self.ensaio, self.prof, self.smooth_s)
        ev = expr.Evaluator(self.ensaio, ctx.elements, ctx.cfg_thermal)
        n_al, n_na = 0, 0
        for i in range(self.table.rowCount()):
            key = self._key_at(i)
            if self.table.item(i, 0).checkState() != QtCore.Qt.Checked:
                self.table.item(i, 5).setText("desligada")
                continue
            run = self._run_key(ctx, *key, ev)
            self._result_cell(key, run)
            n_al += len(run.alertas)
            n_na += not run.avaliada
        self.result.setHtml(f"<b>{html.escape(self.ensaio.name)}</b>: {n_al} alerta(s) com este perfil "
                            f"(ainda não salvo); {n_na} regra(s) não avaliada(s) por falta de sinais.")


def _run_html(name, run) -> str:
    if not run.avaliada:
        return (f"<b>{html.escape(name)}</b>: regra <b>não avaliada</b> "
                f"({html.escape(run.motivo or 'faltam sinais')}).")
    if not run.alertas:
        return f"<b>{html.escape(name)}</b>: nenhum alerta. ✔"
    items = "".join(
        f"<li><b>{a.nivel}</b> · {html.escape(a.titulo)}"
        f"{'' if a.t_ini is None else f' ({a.t_ini / 60:.1f}–{(a.t_fim or a.t_ini) / 60:.1f} min)'}"
        f"<br><small>{html.escape(a.detalhe)}</small></li>" for a in run.alertas)
    return f"<b>{html.escape(name)}</b>: {len(run.alertas)} alerta(s)<ul>{items}</ul>"


def _split(txt: str) -> list[str]:
    return [s.strip() for s in str(txt).replace(";", ",").split(",") if s.strip()]


def _clear_layout(lay):
    while lay.count():
        it = lay.takeAt(0)
        if it.widget() is not None:
            it.widget().deleteLater()
        elif it.layout() is not None:
            _clear_layout(it.layout())
