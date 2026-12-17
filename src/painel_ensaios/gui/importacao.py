"""Aba Importação: junta as fontes de dados de um ensaio no dataset unificado."""
from __future__ import annotations

import html
import traceback

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets

from .. import ingest, model, schema
from .configuracao import info_box

CORES = ["#1f77b4", "#d62728", "#2ca02c", "#9467bd", "#ff7f0e", "#8c564b", "#17becf", "#7f7f7f"]


class Tarefa(QtCore.QObject):
    """Roda uma função fora da interface: fn(progress) -> resultado."""
    done = QtCore.Signal(object)
    progress = QtCore.Signal(str)
    finished = QtCore.Signal()

    def __init__(self, fn):
        super().__init__()
        self.fn = fn

    @QtCore.Slot()
    def run(self):
        try:
            res = self.fn(lambda m: self.progress.emit(str(m)))
        except Exception as ex:  # noqa: BLE001
            ex.tb = traceback.format_exc()
            res = ex
        self.done.emit(res)
        self.finished.emit()


class _Receptor(QtCore.QObject):
    """Recebe os sinais da tarefa na thread da interface (conexão enfileirada)."""

    def __init__(self, on_done, on_progress, parent):
        super().__init__(parent)
        self._d, self._p = on_done, on_progress

    @QtCore.Slot(object)
    def done(self, res):
        self._d(res)
        self.deleteLater()

    @QtCore.Slot(str)
    def progress(self, msg):
        if self._p:
            self._p(msg)


def rodar(parent, fn, on_done, on_progress=None):
    """Executa fn numa QThread; on_done/on_progress rodam na thread da interface."""
    th = QtCore.QThread(parent)
    w = Tarefa(fn)
    rec = _Receptor(on_done, on_progress, parent)
    w.moveToThread(th)
    th.started.connect(w.run)
    w.done.connect(rec.done)
    w.progress.connect(rec.progress)
    w.finished.connect(th.quit)
    th._tarefa, th._receptor = w, rec          # mantém as referências vivas
    th.start()
    return th


def _spin(minimo, maximo, dec=1, sufixo=" s", tip=""):
    s = QtWidgets.QDoubleSpinBox()
    s.setRange(minimo, maximo)
    s.setDecimals(dec)
    s.setSuffix(sufixo)
    s.setKeyboardTracking(False)
    s.setToolTip(tip)
    return s


class ImportPanel(QtWidgets.QWidget):
    """Planeja (lê as fontes e alinha), deixa ajustar e grava o dataset unificado."""
    gerado = QtCore.Signal(object)          # TestRef importado
    mensagem = QtCore.Signal(str)

    COLS = ["Use", "Source", "File", "Start (clock)", "Automatic (s)", "Manual adjustment (s)",
            "Offset (s)", "How it was aligned"]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.ref: model.TestRef | None = None
        self.imp: ingest.Importacao | None = None
        self.with_orion = True
        self._pendente = False
        self._thread = None
        self._carregando = False
        self._build()
        self._set_enabled(False)

    # ------------------------------------------------------------ interface
    def _build(self):
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)
        outer.addWidget(info_box(
            "<b>Import</b> merges the test files (one table per <i>data source</i>) into a "
            "<b>unified dataset</b>, written to the test folder itself: <code>&lt;test&gt;_unifiedDataset"
            ".csv</code> (used by Validation), <code>.mat</code> (MATLAB) and <code>.yaml</code> (recipe).",
            "<ol style='margin:0'><li>Choose the <i>Main source</i>: the time reference of the dataset "
            "(default: the one in the recipe or the one marked in Settings › File reading).</li><li>Each source is aligned by the variation of V_mod (or of the flow) compared with the main source or "
            "with another source already aligned; with no signal in common, the file clocks are used (<i>Automatic</i> column). "
            "Check in the plots (voltage on top, charge/discharge |current| below) and correct with "
            "<i>Manual adjustment</i> if needed.</li>"
            "<li>Drag the grey band (or use Start/End) to cut the beginning and end of the test. The dataset "
            "time starts at zero at the cut.</li>"
            "<li>All sources are resampled at the <i>Step</i> (linear interpolation) and merged, keeping the original "
            "column names. A column repeated in two sources gets the source name at the end.</li>"
            "<li>Description, notes, cuts and adjustments are kept in the recipe and come back on reimport.</li></ol>",
            aberto=False))

        self.lbl = QtWidgets.QLabel("Pick a test in the list.")
        self.lbl.setWordWrap(True)
        self.lbl.setTextFormat(QtCore.Qt.RichText)
        outer.addWidget(self.lbl)

        # avisos do alinhamento numa sanfona (fechada por padrão: ocupam muito espaço)
        self.btn_avisos = QtWidgets.QToolButton()
        self.btn_avisos.setCheckable(True)
        self.btn_avisos.setChecked(False)
        self.btn_avisos.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
        self.btn_avisos.setArrowType(QtCore.Qt.RightArrow)
        self.btn_avisos.setAutoRaise(True)
        self.btn_avisos.setStyleSheet("QToolButton { color: #a65f00; font-weight: bold; }")
        self.btn_avisos.setToolTip("Click to show or hide the alignment warnings")
        self.btn_avisos.toggled.connect(self._toggle_avisos)
        self.lbl_avisos = QtWidgets.QLabel()
        self.lbl_avisos.setWordWrap(True)
        self.lbl_avisos.setTextFormat(QtCore.Qt.RichText)
        self.lbl_avisos.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        self.lbl_avisos.setContentsMargins(18, 0, 0, 4)
        self.lbl_avisos.setAlignment(QtCore.Qt.AlignTop | QtCore.Qt.AlignLeft)
        self.scr_avisos = QtWidgets.QScrollArea()
        self.scr_avisos.setWidget(self.lbl_avisos)
        self.scr_avisos.setWidgetResizable(True)
        self.scr_avisos.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.scr_avisos.setMaximumHeight(180)
        self.scr_avisos.hide()
        self.btn_avisos.hide()
        outer.addWidget(self.btn_avisos)
        outer.addWidget(self.scr_avisos)

        split = QtWidgets.QSplitter(QtCore.Qt.Vertical)
        outer.addWidget(split, 1)

        top = QtWidgets.QWidget()
        tl = QtWidgets.QVBoxLayout(top)
        tl.setContentsMargins(0, 0, 0, 0)
        gb = QtWidgets.QGroupBox("Test")
        form = QtWidgets.QFormLayout(gb)
        self.ed_desc = QtWidgets.QLineEdit()
        self.ed_desc.setPlaceholderText("e.g. 1C discharge at 30 °C, fluid at 10 °C, 10 L/min")
        self.ed_desc.setToolTip("Short description of the test. Stored in the recipe (.yaml) and shown in Validation.")
        self.ed_obs = QtWidgets.QPlainTextEdit()
        self.ed_obs.setPlaceholderText("Notes: what happened, problems, what to check…")
        self.ed_obs.setToolTip("Free text. Stored in the recipe (.yaml) and shown in Validation.")
        self.ed_obs.setMaximumHeight(70)
        form.addRow("Description:", self.ed_desc)
        form.addRow("Notes:", self.ed_obs)
        tl.addWidget(gb)

        gb = QtWidgets.QGroupBox("Data sources and alignment")
        gl = QtWidgets.QVBoxLayout(gb)
        self.table = QtWidgets.QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.verticalHeader().hide()
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        self.table.setWordWrap(False)
        hh = self.table.horizontalHeader()
        for c in range(len(self.COLS) - 1):
            hh.setSectionResizeMode(c, QtWidgets.QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(len(self.COLS) - 1, QtWidgets.QHeaderView.Stretch)
        tips = ["Uncheck to leave the source out of the dataset",
                "Name of the data source (Settings › File reading)",
                "File read for this source",
                "Start according to the file clock (LabVIEW without date: estimated)",
                "Computed offset: source time + offset = main source time",
                "Manual correction added to the automatic one (positive = the source moves right in the plot)",
                "Automatic + manual adjustment",
                "How the automatic alignment was obtained"]
        for c, t in enumerate(tips):
            self.table.horizontalHeaderItem(c).setToolTip(t)
        self.table.itemChanged.connect(self._on_item)
        gl.addWidget(self.table)

        row = QtWidgets.QHBoxLayout()
        row.addWidget(QtWidgets.QLabel("Main source:"))
        self.cmb_principal = QtWidgets.QComboBox()
        self.cmb_principal.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToContents)
        self.cmb_principal.setToolTip(
            "Source used as the time reference: the others are aligned to it and the cuts are in "
            "its time. When changed, the alignment is recomputed and cuts and manual adjustments are reset.\n"
            "Default: the one in the recipe; without a recipe, the one marked as principal in Settings › File reading.")
        self.cmb_principal.activated.connect(self._trocar_principal)
        row.addWidget(self.cmb_principal)
        row.addSpacing(16)
        row.addWidget(QtWidgets.QLabel("Check with:"))
        self.cmb_sinal = QtWidgets.QComboBox()
        self.cmb_sinal.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToContents)
        self.cmb_sinal.setMinimumContentsLength(22)
        self.cmb_sinal.setToolTip("Signal shown in the plot to check the alignment (the same in every source)")
        self.cmb_sinal.currentIndexChanged.connect(lambda _: self._plot())
        row.addWidget(self.cmb_sinal)
        row.addSpacing(16)
        self.sp_passo = _spin(0.01, 3600, 2, " s", "Step of the unified dataset (linear resampling)")
        self.sp_ini = _spin(-1e7, 1e7, 1, " s", "Start cut, in main source time")
        self.sp_fim = _spin(-1e7, 1e7, 1, " s", "End cut, in main source time")
        for lab, w in (("Step:", self.sp_passo), ("Start:", self.sp_ini), ("End:", self.sp_fim)):
            row.addWidget(QtWidgets.QLabel(lab))
            row.addWidget(w)
        b = QtWidgets.QPushButton("Whole test")
        b.setToolTip("Cut from the start to the end of the main source")
        b.clicked.connect(self._corte_tudo)
        row.addWidget(b)
        row.addStretch(1)
        gl.addLayout(row)
        tl.addWidget(gb)
        split.addWidget(top)

        graf = QtWidgets.QSplitter(QtCore.Qt.Vertical)
        self.plot = pg.PlotWidget()
        self.plot.showGrid(x=True, y=True, alpha=0.3)
        self.plot.addLegend(offset=(10, 5))
        self.region = pg.LinearRegionItem(brush=pg.mkBrush(120, 120, 120, 40))
        self.region.setZValue(-10)
        self.region.sigRegionChangeFinished.connect(self._from_region)
        # correntes de carga/descarga em valor absoluto (o sinal muda entre Orion e fonte)
        self.plot_i = pg.PlotWidget()
        self.plot_i.showGrid(x=True, y=True, alpha=0.3)
        self.plot_i.addLegend(offset=(10, 5))
        self.plot_i.setLabel("left", "|Corrente|", units="A")
        self.plot_i.setLabel("bottom", "Main source time (min)")
        self.plot_i.setXLink(self.plot)
        self.region_i = pg.LinearRegionItem(brush=pg.mkBrush(120, 120, 120, 40), movable=False)
        self.region_i.setZValue(-10)
        graf.addWidget(self.plot)
        graf.addWidget(self.plot_i)
        graf.setSizes([300, 200])
        split.addWidget(graf)
        split.setSizes([330, 500])

        row = QtWidgets.QHBoxLayout()
        self.btn_auto = QtWidgets.QPushButton("↺ Reset manual adjustments")
        self.btn_auto.setToolTip("Back to the automatic alignment (adjustments = 0)")
        self.btn_auto.clicked.connect(self._zerar)
        self.btn_reler = QtWidgets.QPushButton("⟳ Reread files")
        self.btn_reler.setToolTip("Reads the sources again and recomputes the automatic alignment")
        self.btn_reler.clicked.connect(lambda: self.analisar(force=True))
        self.btn_gerar = QtWidgets.QPushButton("💾 Build unified dataset")
        self.btn_gerar.setToolTip("Writes <test>_unifiedDataset.csv, .mat and .yaml to the test folder")
        self.btn_gerar.setStyleSheet("QPushButton { font-weight: bold; padding: 4px 14px; }")
        self.btn_gerar.clicked.connect(self.gerar)
        row.addWidget(self.btn_auto)
        row.addWidget(self.btn_reler)
        row.addStretch(1)
        row.addWidget(self.btn_gerar)
        outer.addLayout(row)

        for s in (self.sp_ini, self.sp_fim):
            s.valueChanged.connect(self._from_spins)

    def _set_enabled(self, on: bool):
        for w in (self.ed_desc, self.ed_obs, self.table, self.cmb_principal, self.cmb_sinal, self.sp_passo, self.sp_ini,
                  self.sp_fim, self.btn_auto, self.btn_gerar):
            w.setEnabled(on)
        self.btn_reler.setEnabled(self.ref is not None and self._thread is None)

    # ------------------------------------------------------------ ensaio
    def set_ref(self, ref, with_orion=True):
        if self.ref is not None and ref is not None and ref.key == self.ref.key and self.imp is not None:
            return
        self.ref, self.with_orion, self.imp = ref, with_orion, None
        self._clear()
        self._status()
        self._pendente = True
        if self.isVisible():
            self.analisar()

    def showEvent(self, ev):
        super().showEvent(ev)
        if self._pendente:
            self.analisar()

    def _clear(self):
        self.table.setRowCount(0)
        self.plot.clear()
        self.plot_i.clear()
        self.ed_desc.clear()
        self.ed_obs.clear()
        self.cmb_principal.clear()
        self._avisos()
        self._set_enabled(False)

    def _status(self, extra=""):
        if self.ref is None:
            self.lbl.setText("Pick a test in the list.")
            return
        p = ingest.caminhos(self.ref)
        if p["csv"].is_file():
            rec = ingest.ler_receita(self.ref)
            st = (f"✅ Unified dataset: <code>{html.escape(p['csv'].name)}</code> "
                  f"({html.escape(ingest.resumo_receita(rec)) or 'no recipe'})")
        else:
            st = "⚪ Not imported yet"
        self.lbl.setText(f"<b style='font-size:13pt'>{html.escape(self.ref.name)}</b><br>{st}"
                         + (f"<br>{extra}" if extra else ""))

    def analisar(self, force=False, principal=None):
        if self.ref is None or self._thread is not None:
            return
        self._pendente = False
        manter = None
        if force:
            if self.imp is not None:   # o que foi digitado e ainda não gravado
                manter = (self.ed_desc.text(), self.ed_obs.toPlainText(), self.sp_passo.value())
                principal = principal or self.imp.principal.nome
            self.imp = None
        ref, orion = self.ref, self.with_orion
        self._status("Reading the sources and computing the alignment…")
        self._avisos()
        self._set_enabled(False)
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.BusyCursor)
        self._thread = rodar(self, lambda say: ingest.planejar(ref, orion, say, principal),
                             lambda res: self._planejado(ref, res, manter), self.mensagem.emit)

    def _trocar_principal(self, idx):
        nome = self.cmb_principal.itemData(idx)
        if self.imp is None or not nome or nome == self.imp.principal.nome:
            return
        self.analisar(force=True, principal=nome)

    def _fim_thread(self):
        QtWidgets.QApplication.restoreOverrideCursor()
        self._thread = None

    def _planejado(self, ref, res, manter=None):
        self._fim_thread()
        if self.ref is None or ref.key != self.ref.key:
            self._pendente = True
            if self.isVisible():
                self.analisar()
            return
        if isinstance(res, Exception):
            self._status(f"<span style='color:#b00'>Could not read the sources: {html.escape(str(res))}</span>")
            self.btn_reler.setEnabled(True)
            return
        self.imp = res
        if manter is not None:
            res.descricao, res.observacoes, res.passo_s = manter
        self._fill()
        self._status()
        self._avisos()
        self._set_enabled(True)
        self.mensagem.emit(f"{ref.name}: {len(res.fontes)} source(s) read")

    def _avisos(self):
        """Atualiza a sanfona de avisos do alinhamento."""
        al = list(self.imp.alertas) if self.imp else []
        if not al:
            self.btn_avisos.hide()
            self.scr_avisos.hide()
            return
        n = len(al)
        self.btn_avisos.setText(f"{n} alignment warning{'s' if n > 1 else ''}: "
                                + "; ".join(a for a, _ in al)[:140]
                                + ("…" if len("; ".join(a for a, _ in al)) > 140 else ""))
        self.lbl_avisos.setText("".join(
            f"<span style='color:#a65f00'><b>⚠ {html.escape(a)}</b></span><br>"
            f"<span style='color:#555; font-size:9pt'>{html.escape(b)}</span><br>" for a, b in al))
        self.btn_avisos.show()
        self._toggle_avisos(self.btn_avisos.isChecked())

    def _toggle_avisos(self, aberto):
        self.btn_avisos.setArrowType(QtCore.Qt.DownArrow if aberto else QtCore.Qt.RightArrow)
        aberto = aberto and not self.btn_avisos.isHidden()
        if aberto:
            w = max(200, self.scr_avisos.viewport().width() or self.width() - 30)
            self.scr_avisos.setFixedHeight(min(180, self.lbl_avisos.heightForWidth(w) + 8))
        self.scr_avisos.setVisible(aberto)

    def _fill(self):
        imp = self.imp
        self._carregando = True
        self.ed_desc.setText(imp.descricao)
        self.ed_obs.setPlainText(imp.observacoes)
        self.cmb_principal.clear()
        for f in imp.fontes:
            self.cmb_principal.addItem(f.nome, f.nome)
            self.cmb_principal.setItemData(self.cmb_principal.count() - 1, f.path.name, QtCore.Qt.ToolTipRole)
        self.cmb_principal.setCurrentIndex(0)
        self.table.setRowCount(len(imp.fontes))
        for r, f in enumerate(imp.fontes):
            it = QtWidgets.QTableWidgetItem()
            it.setFlags(QtCore.Qt.ItemIsUserCheckable | QtCore.Qt.ItemIsEnabled)
            it.setCheckState(QtCore.Qt.Checked if f.usar else QtCore.Qt.Unchecked)
            if f.principal:
                it.setFlags(QtCore.Qt.ItemIsEnabled)
                it.setToolTip("Main source: always used")
            self.table.setItem(r, 0, it)
            cor = QtGui.QColor(CORES[r % len(CORES)])
            vals = [f.nome + (" (main)" if f.principal else ""), f.path.name,
                    f"{f.t0:%Y-%m-%d %H:%M:%S}" if f.t0 else "—",
                    "—" if f.principal else f"{f.auto_s:+.1f}", "", "", f.descricao]
            for c, v in enumerate(vals, start=1):
                it = QtWidgets.QTableWidgetItem(v)
                it.setFlags(QtCore.Qt.ItemIsEnabled)
                if c == 7:
                    it.setToolTip(v)
                if c == 1:
                    it.setForeground(cor)
                    f_ = it.font()
                    f_.setBold(True)
                    it.setFont(f_)
                self.table.setItem(r, c, it)
            sp = _spin(-1e7, 1e7, 1, " s", "Manual correction of this source's alignment")
            sp.setValue(f.ajuste_s)
            sp.setEnabled(not f.principal)
            sp.valueChanged.connect(lambda v, f=f, r=r: self._ajuste(f, r, v))
            self.table.setCellWidget(r, 5, sp)
            self._total(r, f)
        self.table.resizeRowsToContents()
        h = self.table.horizontalHeader().height() + 2 * self.table.frameWidth() + 4
        h += sum(self.table.rowHeight(r) for r in range(self.table.rowCount()))
        self.table.setFixedHeight(min(h, 260))
        # sinais para conferir: os que existem em mais de uma fonte (sincronizar primeiro)
        from .. import config
        pref = list((config.load("leitura").get("sincronizar") or {}).get("sinais") or [])
        cont = {}
        for f in imp.fontes:
            for c in f.ref_df.columns:
                if c != "t_s" and f.ref_df[c].notna().sum() > 2:
                    cont[c] = cont.get(c, 0) + 1
        comuns = [s for s in pref if cont.get(s, 0) > 1] + \
                 sorted(s for s, n in cont.items() if n > 1 and s not in pref)
        if not comuns:
            comuns = [s for s in pref if s in cont] + sorted(s for s in cont if s not in pref)
        atual = self.cmb_sinal.currentData()
        self.cmb_sinal.blockSignals(True)
        self.cmb_sinal.clear()
        for s in comuns:
            info = schema.signal_info(s)
            self.cmb_sinal.addItem(f"{info.label} ({s})", s)
        i = self.cmb_sinal.findData(atual)
        self.cmb_sinal.setCurrentIndex(max(i, 0))
        self.cmb_sinal.blockSignals(False)
        self.sp_passo.setValue(imp.passo_s)
        self.sp_ini.blockSignals(True)
        self.sp_fim.blockSignals(True)
        self.sp_ini.setValue(imp.inicio_s)
        self.sp_fim.setValue(imp.fim_efetivo)
        self.sp_ini.blockSignals(False)
        self.sp_fim.blockSignals(False)
        self._carregando = False
        self._plot()

    def _total(self, r, f):
        it = self.table.item(r, 6)
        if it is not None:
            it.setText("0" if f.principal else f"{f.deslocamento_s:+.1f}")

    def _ajuste(self, f, r, v):
        f.ajuste_s = float(v)
        self._total(r, f)
        self._plot()

    def _on_item(self, it):
        if self._carregando or self.imp is None or it.column() != 0:
            return
        f = self.imp.fontes[it.row()]
        f.usar = it.checkState() == QtCore.Qt.Checked
        self._plot()

    def _zerar(self):
        if self.imp is None:
            return
        for r, f in enumerate(self.imp.fontes):
            w = self.table.cellWidget(r, 5)
            if w is not None:
                w.setValue(0.0)

    def _corte_tudo(self):
        if self.imp is None:
            return
        self.sp_ini.setValue(0.0)
        self.sp_fim.setValue(self.imp.principal.duracao_s)

    def _from_spins(self, *_):
        if self.imp is None or self._carregando:
            return
        self.region.blockSignals(True)
        self.region.setRegion((self.sp_ini.value() / 60, self.sp_fim.value() / 60))
        self.region.blockSignals(False)
        self.region_i.setRegion((self.sp_ini.value() / 60, self.sp_fim.value() / 60))

    def _from_region(self):
        a, b = self.region.getRegion()
        self.region_i.setRegion((a, b))
        self.sp_ini.blockSignals(True)
        self.sp_fim.blockSignals(True)
        self.sp_ini.setValue(round(a * 60, 1))
        self.sp_fim.setValue(round(b * 60, 1))
        self.sp_ini.blockSignals(False)
        self.sp_fim.blockSignals(False)

    def _plot(self):
        if self.imp is None:
            return
        sig = self.cmb_sinal.currentData()
        self.plot.clear()
        self.plot_i.clear()
        self.plot.addItem(self.region)
        self.plot_i.addItem(self.region_i)
        if sig:
            info = schema.signal_info(sig)
            self.plot.setLabel("left", info.label, units=info.unit if info.unit else None)
        correntes = [k for k, v in schema.all_signals().items() if str(v.get("unit", "")) == "A"]
        for r, f in enumerate(self.imp.fontes):
            if not f.usar:
                continue
            t = (f.ref_df["t_s"].to_numpy(dtype=float) + f.deslocamento_s) / 60
            pen = pg.mkPen(CORES[r % len(CORES)], width=1.4 if f.principal else 1.1)
            if sig and sig in f.ref_df:
                self.plot.plot(t, f.ref_df[sig].to_numpy(dtype=float), pen=pen,
                               name=f"{f.nome} ({f.deslocamento_s:+.0f} s)", connect="finite", skipFiniteCheck=True)
            for c in correntes:
                if c in f.ref_df and f.ref_df[c].notna().sum() > 2:
                    self.plot_i.plot(t, np.abs(f.ref_df[c].to_numpy(dtype=float)), pen=pen,
                                     name=f"{f.nome}: {schema.signal_info(c).label}", connect="finite",
                                     skipFiniteCheck=True)
        reg = (self.sp_ini.value() / 60, self.sp_fim.value() / 60)
        self.region.blockSignals(True)
        self.region.setRegion(reg)
        self.region.blockSignals(False)
        self.region_i.setRegion(reg)

    # ------------------------------------------------------------ gravar
    def _coletar(self):
        imp = self.imp
        imp.descricao = self.ed_desc.text().strip()
        imp.observacoes = self.ed_obs.toPlainText().strip()
        imp.passo_s = self.sp_passo.value()
        imp.inicio_s = self.sp_ini.value()
        fim = self.sp_fim.value()
        imp.fim_s = None if abs(fim - imp.principal.duracao_s) < 1e-6 else fim
        return imp

    def gerar(self):
        if self.imp is None or self._thread is not None:
            return
        imp = self._coletar()
        if imp.fim_efetivo <= imp.inicio_s:
            QtWidgets.QMessageBox.warning(self, "Import", "The end of the cut must be after the start.")
            return
        p = ingest.caminhos(imp.ref)
        if p["csv"].exists():
            ok = QtWidgets.QMessageBox.question(
                self, "Import", f"{p['csv'].name} already exists. Replace it with the new dataset?")
            if ok != QtWidgets.QMessageBox.Yes:
                return
        ref = imp.ref
        self._set_enabled(False)
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.BusyCursor)
        self._thread = rodar(self, lambda say: ingest.importar(ref, imp=imp, progress=say),
                             lambda res: self._gravado(ref, res), self.mensagem.emit)

    def _gravado(self, ref, res):
        self._fim_thread()
        self._set_enabled(self.imp is not None)
        if isinstance(res, Exception):
            QtWidgets.QMessageBox.critical(self, "Import", f"Could not write the dataset:\n{res}")
            return
        self._status()
        self._avisos()
        self.mensagem.emit(f"Unified dataset written: {res['csv']}")
        self.gerado.emit(ref)
