"""App desktop (PySide6 + pyqtgraph)."""
from __future__ import annotations

import html
import sys
import traceback
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets

from .. import __version__, checks, config, ingest, model, panels, profiles, report, schema
from .ajuda import help_html
from .configuracao import ConfigPage
from .importacao import ImportPanel, rodar

warnings.filterwarnings("ignore")
pg.setConfigOptions(antialias=False, background="w", foreground="k")

PALETA = report.PALETA
COR_NIVEL = {"erro": QtGui.QColor(214, 39, 40, 45), "aviso": QtGui.QColor(255, 160, 0, 40)}
COR_LINHA = {"erro": QtGui.QColor("#fde2e2"), "aviso": QtGui.QColor("#fff1d6"), "info": QtGui.QColor("#eef5fb")}


# ------------------------------------------------------------------ worker
class Worker(QtCore.QObject):
    done = QtCore.Signal(object, object)      # (ref, Report | Exception)
    progress = QtCore.Signal(str)
    finished = QtCore.Signal()

    def __init__(self, refs, with_orion, perfil=None):
        super().__init__()
        self.refs, self.with_orion, self.perfil = refs, with_orion, perfil
        self._stop = False

    def stop(self):
        self._stop = True

    @QtCore.Slot()
    def run(self):
        for i, ref in enumerate(self.refs, 1):
            if self._stop:
                break
            try:
                self.progress.emit(f"[{i}/{len(self.refs)}] {ref.name}")
                e = model.load(ref, with_orion=self.with_orion, progress=lambda m: self.progress.emit(m))
                rep = checks.run(e, perfil=self.perfil)
                self.done.emit(ref, rep)
            except Exception as ex:  # noqa: BLE001
                ex.tb = traceback.format_exc()
                self.done.emit(ref, ex)
        self.finished.emit()


# ------------------------------------------------------------------ gráficos
class PlotStack(pg.GraphicsLayoutWidget):
    """Gráficos empilhados com eixo de tempo comum e eixo y secundário."""

    def __init__(self):
        super().__init__()
        self.plots: list[pg.PlotItem] = []
        self._vb2: list[pg.ViewBox] = []
        self.regions: list[pg.LinearRegionItem] = []

    def clear_all(self):
        for p, vb2 in zip(self.plots, self._vb2):
            if vb2 is not None:
                try:
                    p.vb.sigResized.disconnect()
                except (RuntimeError, TypeError):
                    pass
                vb2.clear()
                if vb2.scene() is not None:
                    vb2.scene().removeItem(vb2)
                vb2.deleteLater()
        self.clear()
        self.plots, self._vb2, self.regions = [], [], []

    def _make_plot(self, row, title, ylabel, y2label, ausentes=()):
        tit = f"<b>{html.escape(title)}</b>"
        if ausentes:
            tit += (f"<span style='color:#999; font-size:8pt'>  (unknown name: "
                    f"{html.escape(', '.join(ausentes[:8]))}{'…' if len(ausentes) > 8 else ''})</span>")
        p = self.addPlot(row=row, col=0, title=tit)
        p.showGrid(x=True, y=True, alpha=0.25)
        p.setLabel("left", ylabel)
        p.setDownsampling(auto=True, mode="peak")
        p.setClipToView(True)
        leg = p.addLegend(offset=(5, 2), labelTextSize="8pt", colCount=3, verSpacing=-6, horSpacing=12)
        leg.setBrush(pg.mkBrush(255, 255, 255, 150))
        vb2 = None
        if y2label:
            vb2 = pg.ViewBox()
            p.showAxis("right")
            p.scene().addItem(vb2)
            p.getAxis("right").linkToView(vb2)
            p.getAxis("right").setLabel(y2label)
            vb2.setXLink(p)

            def sync(_=None, p=p, vb2=vb2):
                vb2.setGeometry(p.vb.sceneBoundingRect())
                vb2.linkedViewChanged(p.vb, vb2.XAxis)
            p.vb.sigResized.connect(sync)
            sync()
        if self.plots:
            p.setXLink(self.plots[0])
        self.plots.append(p)
        self._vb2.append(vb2)
        return p, vb2, leg

    def show_report(self, rep):
        self.clear_all()
        t = panels.time_axis(rep)
        pans = panels.build(rep)
        dur = max(rep.ensaio.duration_s, 1.0)
        for row, pan in enumerate(pans):
            p, vb2, leg = self._make_plot(row, pan.title, pan.ylabel, pan.y2label, pan.ausentes)
            if pan.band:
                # FillBetweenItem não aceita NaN (derruba o Qt): preenche buracos e reduz pontos
                ylo = pd.Series(pan.band[1]).interpolate(limit_direction="both").to_numpy()
                yhi = pd.Series(pan.band[2]).interpolate(limit_direction="both").to_numpy()
                if np.isfinite(ylo).all() and np.isfinite(yhi).all():
                    tl, ylo = panels.decimate(t, ylo, 6000)
                    _, yhi = panels.decimate(t, yhi, 6000)
                    lo = pg.PlotCurveItem(tl, ylo, pen=pg.mkPen(None))
                    hi = pg.PlotCurveItem(tl, yhi, pen=pg.mkPen(None))
                    fill = pg.FillBetweenItem(lo, hi, brush=pg.mkBrush(150, 150, 150, 70))
                    p.addItem(fill)
                    # amostra própria na legenda (a do FillBetweenItem derruba o Qt)
                    leg.addItem(pg.PlotDataItem([0, 1], [0, 0], pen=pg.mkPen((150, 150, 150), width=8)), pan.band[0])
            for i, tr in enumerate(pan.traces):
                pen = pg.mkPen(PALETA[i % len(PALETA)], width=1.3,
                               style=QtCore.Qt.DashLine if tr.dash else QtCore.Qt.SolidLine)
                item = pg.PlotDataItem(t, tr.y, pen=pen, name=f"{tr.name} [{tr.unit}]", connect="finite")
                if tr.axis == "y2" and vb2 is not None:
                    vb2.addItem(item)
                    leg.addItem(item, f"{tr.name} [{tr.unit}]")
                else:
                    p.addItem(item)
                item.setDownsampling(auto=True, method="peak")
                item.setClipToView(True)
            for a in report.shaded_alerts(rep):
                t1 = a.t_fim if a.t_fim and a.t_fim > a.t_ini else a.t_ini + 10
                reg = pg.LinearRegionItem((a.t_ini / 60, t1 / 60), movable=False,
                                          brush=pg.mkBrush(COR_NIVEL[a.nivel]), pen=pg.mkPen(None))
                reg.setZValue(-10)
                reg.setToolTip(f"{a.titulo}\n{a.detalhe}")
                p.addItem(reg)
            if vb2 is not None:
                vb2.enableAutoRange(axis=pg.ViewBox.YAxis)
        if self.plots:
            self.plots[-1].setLabel("bottom", "Time (min)")
            self.plots[0].setXRange(t[0], t[-1], padding=0.01)
        _ = dur

    def zoom(self, t0_min, t1_min):
        if not self.plots:
            return
        pad = max(0.15 * (t1_min - t0_min), 1.0)
        self.plots[0].setXRange(t0_min - pad, t1_min + pad, padding=0)
        for p in self.plots:
            p.enableAutoRange(axis=pg.ViewBox.YAxis)


class Explorer(QtWidgets.QWidget):
    """Escolha livre de sinais num gráfico."""

    def __init__(self):
        super().__init__()
        lay = QtWidgets.QHBoxLayout(self)
        left = QtWidgets.QVBoxLayout()
        self.filter = QtWidgets.QLineEdit(placeholderText="filter signals…")
        self.list = QtWidgets.QListWidget()
        left.addWidget(self.filter)
        left.addWidget(self.list)
        w = QtWidgets.QWidget()
        w.setLayout(left)
        w.setMaximumWidth(300)
        self.plot = pg.PlotWidget()
        self.plot.showGrid(x=True, y=True, alpha=0.25)
        self.plot.addLegend()
        self.plot.setLabel("bottom", "Time (min)")
        self.plot.setDownsampling(auto=True, mode="peak")
        self.plot.setClipToView(True)
        lay.addWidget(w)
        lay.addWidget(self.plot, 1)
        self.list.itemChanged.connect(self.redraw)
        self.filter.textChanged.connect(self._filter)
        self.rep = None

    def set_report(self, rep):
        self.rep = rep
        self.list.blockSignals(True)
        self.list.clear()
        for c in rep.ensaio.df.columns:
            if c == "t_s":
                continue
            info = schema.signal_info(c)
            it = QtWidgets.QListWidgetItem(f"{info.label} [{info.unit}]  ·  {c}")
            it.setData(QtCore.Qt.UserRole, c)
            it.setFlags(it.flags() | QtCore.Qt.ItemIsUserCheckable)
            it.setCheckState(QtCore.Qt.Unchecked)
            self.list.addItem(it)
        self.list.blockSignals(False)
        self.redraw()

    def _filter(self, txt):
        for i in range(self.list.count()):
            it = self.list.item(i)
            it.setHidden(txt.lower() not in it.text().lower())

    def redraw(self, *_):
        self.plot.clear()
        if self.rep is None:
            return
        t = panels.time_axis(self.rep)
        k = 0
        for i in range(self.list.count()):
            it = self.list.item(i)
            if it.checkState() == QtCore.Qt.Checked:
                c = it.data(QtCore.Qt.UserRole)
                self.plot.plot(t, self.rep.ensaio.df[c].to_numpy(float), name=it.text().split("  ·")[0],
                               pen=pg.mkPen(PALETA[k % len(PALETA)], width=1.3), connect="finite")
                k += 1


# ------------------------------------------------------------------ abrir pasta
class OpenDialog(QtWidgets.QDialog):
    """Escolha da pasta, de como agrupar os arquivos e do perfil de verificação."""

    def __init__(self, parent, folder: str, por_pasta: bool, perfil: str | None):
        super().__init__(parent)
        self.setWindowTitle("Open tests")
        self.setMinimumWidth(620)
        lay = QtWidgets.QVBoxLayout(self)
        row = QtWidgets.QHBoxLayout()
        self.ed = QtWidgets.QLineEdit(folder)
        b = QtWidgets.QPushButton("Choose…")
        b.clicked.connect(self._browse)
        row.addWidget(QtWidgets.QLabel("Folder:"))
        row.addWidget(self.ed, 1)
        row.addWidget(b)
        lay.addLayout(row)
        self.chk = QtWidgets.QCheckBox("Each folder with data files is one test (joins its files)")
        self.chk.setChecked(por_pasta)
        self.chk.setToolTip("Checked: all .csv/.mat files in a folder form one test (e.g. a032: LabVIEW + logger + "
                            "Orion + power supply), synchronized and merged into a single dataset.\n"
                            "Unchecked: each data file is a test on its own (e.g. HIL_v2).")
        lay.addWidget(self.chk)
        info = QtWidgets.QLabel(
            "Subfolders are read too. Each file is matched to a <i>data source</i> by its name "
            "(Settings › File reading). When the same file exists as .csv and .mat, the .csv is used.")
        info.setWordWrap(True)
        info.setStyleSheet("color:#555")
        lay.addWidget(info)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(QtWidgets.QLabel("Check profile:"))
        self.cmb = QtWidgets.QComboBox()
        self.cmb.setToolTip("Set of rules used on these tests (Settings › Profiles)")
        for p in profiles.list_profiles():
            if not p.erros:
                self.cmb.addItem(p.nome, p.nome)
                self.cmb.setItemData(self.cmb.count() - 1, p.descricao, QtCore.Qt.ToolTipRole)
        i = self.cmb.findData(perfil)
        self.cmb.setCurrentIndex(max(0, i))
        row.addWidget(self.cmb, 1)
        lay.addLayout(row)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        bb.button(QtWidgets.QDialogButtonBox.Ok).setText("Open")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _browse(self):
        d = QtWidgets.QFileDialog.getExistingDirectory(self, "Folder with the tests", self.ed.text())
        if d:
            self.ed.setText(d)

    def folder(self) -> str:
        return self.ed.text().strip()

    def por_pasta(self) -> bool:
        return self.chk.isChecked()

    def perfil(self) -> str | None:
        return self.cmb.currentData()


# ------------------------------------------------------------------ janela
class MainWindow(QtWidgets.QMainWindow):
    COLS = ["Test", "Imported", "Sources", "Errors", "Warnings", "Duration (min)"]

    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"Thermal test dashboard v{__version__}")
        self.resize(1500, 950)
        self.settings = QtCore.QSettings("UPV-CMT", "PainelEnsaios")
        self.refs: list[model.TestRef] = []
        self.reports: dict[str, object] = {}
        self.current = None
        self._thread = None
        self._show_on_done = None
        cfg_dir = self.settings.value("pasta_config")
        if cfg_dir and Path(cfg_dir).is_dir():
            config.set_user_dir(Path(cfg_dir))
        self._build_ui()
        last = self.settings.value("ultima_pasta")
        if last and Path(last).is_dir():
            self.open_folder(Path(last), self._por_pasta())

    # --- interface
    def _build_ui(self):
        # ---- área Ensaios: barra própria + lista + abas de resultado
        page = QtWidgets.QWidget()
        pl = QtWidgets.QVBoxLayout(page)
        pl.setContentsMargins(0, 0, 0, 0)
        tb = QtWidgets.QToolBar("ensaios")
        tb.setToolButtonStyle(QtCore.Qt.ToolButtonTextOnly)
        pl.addWidget(tb)

        def act(txt, fn, tip):
            a = tb.addAction(txt, fn)
            a.setToolTip(tip)
        act("📂 Open folder…", self.choose_folder, "Choose the folder with the tests (only the names are read now)")
        act("📥 Import all", self.import_all, "Builds the unified dataset of every test in the list "
            "(automatic alignment, or each test's saved recipe)")
        act("🔍 Check all", self.check_all, "Reads and checks every test in the list")
        act("💾 HTML report", self.export_html, "Saves plots and alerts of the open test as an interactive HTML")
        act("📊 Excel summary", self.export_excel, "One row per checked test and a sheet with all alerts")
        self.cmb_perfil = QtWidgets.QComboBox()
        self.cmb_perfil.setMinimumWidth(200)
        self.cmb_perfil.setToolTip("Check profile used on every test in the list. Changing it reruns the "
                                   "checks without rereading the files.")
        self.cmb_perfil.activated.connect(lambda _: self.rerun_checks())
        self._fill_profile_combo()

        mb = self.menuBar()
        m = mb.addMenu("File")
        m.addAction("Open test folder…", self.choose_folder)
        m.addAction("HTML report of the open test…", self.export_html)
        m.addAction("Excel summary…", self.export_excel)
        m.addSeparator()
        m.addAction("Quit", self.close)
        m = mb.addMenu("Settings")
        m.addAction("Settings folder…", self.choose_config_dir)
        m.addAction("Open the settings folder", self.open_config_dir)
        m.addAction("Reload settings", self.reload_config)
        m = mb.addMenu("Help")
        m.addAction("App guide", lambda: self.main.setCurrentWidget(self.help))

        split = QtWidgets.QSplitter()
        pl.addWidget(split, 1)
        left = QtWidgets.QWidget()
        ll = QtWidgets.QVBoxLayout(left)
        ll.setContentsMargins(4, 4, 4, 4)
        self.lbl_root = QtWidgets.QLabel("No folder open")
        self.lbl_root.setWordWrap(True)
        self.filter = QtWidgets.QLineEdit(placeholderText="filter tests (e.g. a03, HIL)…")
        self.filter.textChanged.connect(self._filter_tests)
        self.table = QtWidgets.QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().hide()
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        for c in range(1, len(self.COLS)):
            hh.setSectionResizeMode(c, QtWidgets.QHeaderView.ResizeToContents)
        self.table.itemSelectionChanged.connect(self._on_select)
        ll.addWidget(self.lbl_root)
        ll.addWidget(self.filter)
        ll.addWidget(self.table)
        split.addWidget(left)

        self.tabs = QtWidgets.QTabWidget()
        self.stack = PlotStack()
        self.alert_table = QtWidgets.QTableWidget(0, 6)
        self.alert_table.setHorizontalHeaderLabels(["Level", "Category", "Title", "Detail", "Start (min)", "End (min)"])
        self.alert_table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.alert_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        ah = self.alert_table.horizontalHeader()
        ah.setSectionResizeMode(3, QtWidgets.QHeaderView.Stretch)
        for c, wdt in ((0, 55), (1, 80), (2, 260), (4, 80), (5, 80)):
            self.alert_table.setColumnWidth(c, wdt)
        self.alert_table.setWordWrap(True)
        self.alert_table.cellDoubleClicked.connect(self._zoom_alert)
        self.summary = QtWidgets.QTextBrowser()
        self.explorer = Explorer()
        self.tabs.addTab(self.stack, "Plots")
        self.tabs.addTab(self.alert_table, "Alerts")
        self.tabs.addTab(self.summary, "Summary")
        self.tabs.addTab(self.explorer, "Explore signals")
        for i, t in enumerate(["Stacked plots sharing the time axis; bands = stretches with errors/warnings",
                               "List of alerts; double-click jumps to the stretch in the plots",
                               "Characteristics, data sources and alignment, evaluated rules and columns",
                               "Free choice of signals in one plot"]):
            self.tabs.setTabToolTip(i, t)
        self.importer = ImportPanel()
        self.importer.gerado.connect(self._on_imported)
        self.importer.mensagem.connect(lambda m: self.status.showMessage(m, 8000))
        self.right = QtWidgets.QTabWidget()
        self.right.setStyleSheet("QTabWidget#right > QTabBar::tab { padding: 6px 18px; font-weight: bold; }")
        self.right.setObjectName("right")
        self.right.addTab(self.importer, "📥  Import")
        val = QtWidgets.QWidget()
        vl = QtWidgets.QVBoxLayout(val)
        vl.setContentsMargins(0, 4, 0, 0)
        bar = QtWidgets.QHBoxLayout()
        bar.addWidget(QtWidgets.QLabel("Check profile:"))
        bar.addWidget(self.cmb_perfil)
        self.lbl_perfil = QtWidgets.QLabel("")
        self.lbl_perfil.setStyleSheet("color:#a65f00")
        self.lbl_perfil.setTextFormat(QtCore.Qt.RichText)
        self.lbl_perfil.linkActivated.connect(lambda _: self._profile_problems())
        bar.addWidget(self.lbl_perfil)
        bar.addStretch(1)
        vl.addLayout(bar)
        vl.addWidget(self.tabs, 1)
        self.val_page = val
        self.right.addTab(val, "✅  Validation")
        self.right.setTabToolTip(0, "Merges the test's data sources into the unified dataset (alignment, cuts, "
                                    "description and notes)")
        self.right.setTabToolTip(1, "Checks on the unified dataset: plots, alerts, summary and signals")
        self.right.setCurrentIndex(1)
        self._fill_profile_combo()
        self.right.currentChanged.connect(lambda _: self._refresh_right())
        split.addWidget(self.right)
        split.setSizes([470, 1030])

        # ---- áreas principais
        self.config = ConfigPage()
        self.config.profiles_saved.connect(self._on_profiles_changed)
        self.config.file_saved.connect(self._on_file_saved)
        self.help = QtWidgets.QTextBrowser()
        self.help.setOpenExternalLinks(True)
        self.help.document().setDocumentMargin(18)
        self.main = QtWidgets.QTabWidget()
        self.main.setDocumentMode(True)
        self.main.setStyleSheet("QTabWidget#main > QTabBar::tab { padding: 8px 22px; font-weight: bold; }")
        self.main.setObjectName("main")
        self.main.addTab(page, "🧪  Tests")
        self.main.addTab(self.config, "⚙  Settings")
        self.main.addTab(self.help, "❓  Help")
        self.main.setTabToolTip(0, "Open and check tests: plots, alerts, summary and signals")
        self.main.setTabToolTip(1, "Profiles, checks (rules), signals, file reading and plots")
        self.main.setTabToolTip(2, "User guide, formats, rule types and expression functions")
        self.main.currentChanged.connect(self._on_tab)
        self.setCentralWidget(self.main)
        self.status = self.statusBar()
        # arquivos de configuração editados fora do app (ex. no Bloco de Notas): recarrega sozinho
        self._watch = QtCore.QFileSystemWatcher(self)
        self._watch.fileChanged.connect(self._on_external_change)
        self._watch.directoryChanged.connect(lambda _: self._watch_config())
        self._watch_timer = QtCore.QTimer(self, singleShot=True, interval=400)
        self._watch_timer.timeout.connect(self._external_reload)
        self._watch_pending = set()
        self._watch_config()
        self.status.showMessage("Open the folder with the tests (Pump Tests, DETEBAT Tests, HIL…)")

    # --- pastas e ensaios
    def _por_pasta(self) -> bool:
        return str(self.settings.value("por_pasta", "true")).lower() in ("true", "1")

    def choose_folder(self):
        dlg = OpenDialog(self, self.settings.value("ultima_pasta", str(Path.home())), self._por_pasta(),
                         self.cmb_perfil.currentData())
        if dlg.exec() != QtWidgets.QDialog.Accepted or not dlg.folder():
            return
        self.settings.setValue("por_pasta", dlg.por_pasta())
        i = self.cmb_perfil.findData(dlg.perfil())
        if i >= 0:
            self.cmb_perfil.setCurrentIndex(i)
            self.settings.setValue("perfil", dlg.perfil())
        self.open_folder(Path(dlg.folder()), dlg.por_pasta())

    def open_folder(self, root: Path, por_pasta: bool = True):
        self.settings.setValue("ultima_pasta", str(root))
        self._root, self._root_por_pasta = root, por_pasta
        self.refs = model.discover(root, por_pasta=por_pasta)
        self.reports.clear()
        modo = "each folder with data is one test" if por_pasta else "each file is one test"
        self.lbl_root.setText(f"<b>{html.escape(str(root))}</b><br>{len(self.refs)} test(s) · {modo}")
        self.table.setRowCount(len(self.refs))
        for r, ref in enumerate(self.refs):
            name = QtWidgets.QTableWidgetItem(ref.name)
            name.setToolTip(str(ref.folder) + "\n" + "\n".join(f.name for f in ref.files))
            name.setData(QtCore.Qt.UserRole, ref.key)
            self.table.setItem(r, 0, name)
            for c in range(1, len(self.COLS)):
                self.table.setItem(r, c, QtWidgets.QTableWidgetItem(""))
            self._mark_imported(r, ref)
        self.status.showMessage(f"{len(self.refs)} test(s) found. Click a test to open it.")

    def _filter_tests(self, txt):
        for r in range(self.table.rowCount()):
            self.table.setRowHidden(r, txt.lower() not in self.table.item(r, 0).text().lower())

    def _ref_at(self, row):
        key = self.table.item(row, 0).data(QtCore.Qt.UserRole)
        return next(r for r in self.refs if r.key == key)

    def _mark_imported(self, r, ref):
        it = self.table.item(r, 1)
        if ingest.existe(ref):
            it.setText("✓")
            it.setToolTip(ingest.resumo_receita(ingest.ler_receita(ref)))
        else:
            it.setText("—")
            it.setToolTip("No unified dataset: validation reads the source files directly")
        it.setTextAlignment(QtCore.Qt.AlignCenter)

    def _selected_ref(self):
        rows = self.table.selectionModel().selectedRows()
        return self._ref_at(rows[0].row()) if rows else None

    def _on_select(self):
        self._refresh_right()

    def _refresh_right(self):
        ref = self._selected_ref()
        if ref is None:
            return
        if self.right.currentWidget() is self.importer:
            self.importer.set_ref(ref, True)
            if self.importer._pendente:
                self.importer.analisar()
            return
        if ref.key in self.reports and not isinstance(self.reports[ref.key], Exception):
            if self.current is None or self.current.ensaio.ref.key != ref.key:
                self.show_report(self.reports[ref.key])
        else:
            self._run([ref], show=True)

    def _on_imported(self, ref):
        self.reports.pop(ref.key, None)
        if self.current is not None and self.current.ensaio.ref.key == ref.key:
            self.current = None
        r = self._row_of(ref.key)
        if r is not None:
            self._mark_imported(r, ref)
            for c in range(2, len(self.COLS)):
                self.table.item(r, c).setText("")
                self.table.item(r, c).setBackground(QtGui.QBrush())
            self.table.item(r, 0).setBackground(QtGui.QBrush())

    def import_all(self):
        if not self.refs or self._thread is not None:
            return
        novos = [r for r in self.refs if not ingest.existe(r)]
        box = QtWidgets.QMessageBox(self)
        box.setWindowTitle("Import all")
        box.setText(f"{len(self.refs)} test(s) in the list, {len(novos)} still without a unified dataset.")
        box.setInformativeText("Each test uses the automatic alignment or, if already imported, its saved "
                               "recipe (adjustments, cuts, description). The source files are not changed.")
        b_novos = box.addButton(f"Only the ones not imported ({len(novos)})", QtWidgets.QMessageBox.AcceptRole)
        b_todos = box.addButton(f"All ({len(self.refs)})", QtWidgets.QMessageBox.DestructiveRole)
        box.addButton("Cancel", QtWidgets.QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is b_novos:
            refs = novos
        elif box.clickedButton() is b_todos:
            refs = list(self.refs)
        else:
            return
        if not refs:
            return
        orion = True

        def job(say):
            falhas = []
            for i, ref in enumerate(refs, 1):
                say(f"[{i}/{len(refs)}] Importing {ref.name}")
                try:
                    ingest.importar(ref, orion, say)
                except Exception as ex:  # noqa: BLE001
                    falhas.append(f"{ref.name}: {ex}")
            return falhas

        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.BusyCursor)
        self._thread = rodar(self, job, lambda res: self._imported_all(refs, res),
                             lambda m: self.status.showMessage(m))

    def _imported_all(self, refs, falhas):
        QtWidgets.QApplication.restoreOverrideCursor()
        self._thread = None
        for ref in refs:
            self._on_imported(ref)
        if isinstance(falhas, Exception):
            falhas = [str(falhas)]
        msg = f"{len(refs) - len(falhas)} of {len(refs)} test(s) imported."
        if falhas:
            QtWidgets.QMessageBox.warning(self, "Import all", msg + "\n\nFalhas:\n" + "\n".join(falhas[:30]))
        self.status.showMessage(msg, 10000)
        self.importer.imp = None
        self._refresh_right()

    def check_all(self):
        if self.refs:
            self._run(self.refs, show=False)

    def _run(self, refs, show):
        if self._thread is not None:
            self.status.showMessage("Please wait: still loading…")
            return
        self._show_on_done = refs[0].key if show else None
        self._thread = QtCore.QThread(self)
        self._worker = Worker(refs, True, self.perfil_escolhido())
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.progress.connect(self.status.showMessage)
        self._worker.done.connect(self._on_done)
        self._worker.finished.connect(self._thread.quit)
        self._thread.finished.connect(self._on_thread_end)
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.BusyCursor)
        self._thread.start()

    def _on_thread_end(self):
        QtWidgets.QApplication.restoreOverrideCursor()
        self._thread = None
        self.status.showMessage("Done.", 5000)

    def _row_of(self, key):
        for r in range(self.table.rowCount()):
            if self.table.item(r, 0).data(QtCore.Qt.UserRole) == key:
                return r
        return None

    def _on_done(self, ref, res):
        self.reports[ref.key] = res
        r = self._row_of(ref.key)
        if isinstance(res, Exception):
            if r is not None:
                self.table.item(r, 2).setText("falha")
                self.table.item(r, 0).setBackground(COR_LINHA["erro"])
                self.table.item(r, 0).setToolTip(str(res))
            if self._show_on_done == ref.key:
                self.summary.setHtml(f"<h2>{html.escape(ref.name)}</h2><p><b>Could not read the test:</b> "
                                     f"{html.escape(str(res))}</p><pre>{html.escape(getattr(res, 'tb', ''))}</pre>")
                self.tabs.setCurrentWidget(self.summary)
                self.right.setCurrentWidget(self.val_page)
            return
        if r is not None:
            e = res.ensaio
            vals = [", ".join(e.fontes), str(res.count("erro")), str(res.count("aviso")), f"{e.duration_s / 60:.0f}"]
            for c, v in enumerate(vals, start=2):
                self.table.item(r, c).setText(v)
            cor = COR_LINHA["erro"] if res.count("erro") else COR_LINHA["aviso"] if res.count("aviso") else QtGui.QColor("#e6f4ea")
            for c in range(len(self.COLS)):
                self.table.item(r, c).setBackground(cor)
        if self._show_on_done == ref.key:
            self.show_report(res)

    # --- exibição
    def show_report(self, rep):
        self.current = rep
        self.stack.show_report(rep)
        self._fill_alerts(rep)
        self.summary.setHtml(self._summary_html(rep))
        self.explorer.set_report(rep)
        self.config.set_ensaio(rep.ensaio)
        if self.main.currentWidget() is self.help:
            self._refresh_help()
        e = rep.ensaio
        self.status.showMessage(f"{e.name}: {len(e.df)} samples, read in {e.load_seconds:.1f} s", 8000)

    def recompute_current(self):
        if self.current is None:
            return
        rep = checks.run(self.current.ensaio, perfil=self.perfil_escolhido())
        self.reports[rep.ensaio.ref.key] = rep
        self.show_report(rep)

    # --- perfis e configuração
    def perfil_escolhido(self):
        return self.cmb_perfil.currentData() if hasattr(self, "cmb_perfil") else None

    def _fill_profile_combo(self, keep=None):
        keep = keep or self.cmb_perfil.currentData() or self.settings.value("perfil", profiles.DEFAULT)
        self.cmb_perfil.clear()
        self._ruins = []
        for p in profiles.list_profiles():
            if not p.erros:
                self.cmb_perfil.addItem(p.nome, p.nome)
            else:
                self._ruins.append(p)
        if hasattr(self, "lbl_perfil"):
            n = len(self._ruins)
            self.lbl_perfil.setText(
                f"⚠ {n} old profile file(s) with errors in your settings folder. "
                "<a href='#'>See and fix…</a>" if n else "")
        i = self.cmb_perfil.findData(keep)
        if i < 0:
            i = self.cmb_perfil.findData(profiles.DEFAULT)
        self.cmb_perfil.setCurrentIndex(max(0, i))

    def _profile_problems(self):
        ruins = getattr(self, "_ruins", [])
        if not ruins:
            return
        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle("Profiles with errors")
        dlg.resize(760, 460)
        lay = QtWidgets.QVBoxLayout(dlg)
        txt = QtWidgets.QTextBrowser()
        partes = ["<p>These profile files are in <b>your settings folder</b> and use rules or functions "
                  "that do not exist in this version of the app (usually a copy of the Default profile saved by an "
                  "older version). That is why they are not in the list. The app's <b>Default</b> profile still works.</p>"
                  "<p>If you did not change anything important in it, <b>delete</b> the file. If you did, open it in "
                  "Settings › Profiles and fix the listed rules.</p>"]
        for p in ruins:
            partes.append(f"<h3>{html.escape(p.nome)}</h3><p><code>{html.escape(str(p.path))}</code></p><ul>"
                          + "".join(f"<li>{html.escape(e)}</li>" for e in p.erros[:40]) + "</ul>")
        txt.setHtml("".join(partes))
        lay.addWidget(txt)
        bb = QtWidgets.QDialogButtonBox()
        b_del = bb.addButton("Delete these file(s)", QtWidgets.QDialogButtonBox.DestructiveRole)
        b_open = bb.addButton("Open in Settings › Profiles", QtWidgets.QDialogButtonBox.ActionRole)
        bb.addButton("Close", QtWidgets.QDialogButtonBox.RejectRole)
        lay.addWidget(bb)
        bb.rejected.connect(dlg.reject)

        def excluir():
            ok = QtWidgets.QMessageBox.question(
                dlg, "Delete", "Delete " + ", ".join(str(p.path.name) for p in ruins) + "?\n"
                "The app's Default profile is still available.")
            if ok != QtWidgets.QMessageBox.Yes:
                return
            for p in ruins:
                try:
                    profiles.delete(p)
                except OSError as ex:
                    QtWidgets.QMessageBox.warning(dlg, "Delete", f"Could not delete {p.path}: {ex}")
            dlg.accept()
            self.config.reload_all()
            self._on_profiles_changed(None)

        def abrir():
            dlg.accept()
            self.main.setCurrentWidget(self.config)
            self.config.tabs.setCurrentWidget(self.config.perfis)
            if hasattr(self.config, "bar"):
                cmb = getattr(self.config.bar, "cmb", None)
                if cmb is not None:
                    i = next((k for k in range(cmb.count()) if ruins[0].nome in cmb.itemText(k)), -1)
                    if i >= 0:
                        cmb.setCurrentIndex(i)

        b_del.clicked.connect(excluir)
        b_open.clicked.connect(abrir)
        dlg.exec()

    def rerun_checks(self):
        """Roda de novo as regras nos ensaios já lidos (sem ler os arquivos)."""
        self.settings.setValue("perfil", self.cmb_perfil.currentData())
        perfil = self.perfil_escolhido()
        cur = self.current.ensaio.ref.key if self.current is not None else None
        for key, old in list(self.reports.items()):
            if isinstance(old, Exception):
                continue
            rep = checks.run(old.ensaio, perfil=perfil)
            self._show_on_done = cur
            self._on_done(old.ensaio.ref, rep)
        self._show_on_done = None
        self.status.showMessage("Checks rerun with the chosen profile.", 6000)

    def _on_profiles_changed(self, nome):
        self._fill_profile_combo()
        self.rerun_checks()

    def _reread(self):
        """Sinais e leitura mudam o dataset: descarta o que foi lido e relê o ensaio aberto."""
        cur = self.current.ensaio.ref if self.current is not None else None
        self.reports.clear()
        for r in range(self.table.rowCount()):
            for c in range(1, len(self.COLS)):
                self.table.item(r, c).setText("")
                self.table.item(r, c).setBackground(QtGui.QColor("white"))
            self.table.item(r, 0).setBackground(QtGui.QColor("white"))
        if cur is not None:
            self._run([cur], show=True)

    def _on_file_saved(self, name):
        config.reload()
        if name == "leitura":
            root = getattr(self, "_root", None)
            if root is not None and Path(root).is_dir():
                cur = self.current.ensaio.ref if self.current is not None else None
                self.open_folder(Path(root), self._root_por_pasta)
                if cur is not None:
                    self._run([r for r in self.refs if r.key == cur.key] or [cur], show=True)
        elif name == "graficos":
            if self.current is not None:
                self.show_report(self.current)
        else:
            self._reread()

    def _on_tab(self, _i):
        if self.main.currentWidget() is self.help:
            self._refresh_help()

    def _refresh_help(self):
        e = self.current.ensaio if self.current is not None else None
        prof = profiles.get_or_default(self.perfil_escolhido())
        pos = self.help.verticalScrollBar().value()
        self.help.setHtml(help_html(prof, e))
        self.help.verticalScrollBar().setValue(pos)

    def choose_config_dir(self):
        d = QtWidgets.QFileDialog.getExistingDirectory(
            self, "Settings folder (profiles and .yaml files)", str(config.user_dir()))
        if not d:
            return
        self.settings.setValue("pasta_config", d)
        config.set_user_dir(Path(d))
        self.reload_config()
        self.status.showMessage(f"Settings folder: {d}", 8000)

    def open_config_dir(self):
        d = config.user_dir(create=True)
        QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(d)))

    def _watch_config(self):
        paths = []
        for d in config.search_dirs():
            if d.is_dir():
                paths.append(str(d))
                paths += [str(d / f"{n}.yaml") for n in config.FILES if (d / f"{n}.yaml").is_file()]
        old = self._watch.files() + self._watch.directories()
        if old:
            self._watch.removePaths(old)
        if paths:
            self._watch.addPaths(paths)

    def _on_external_change(self, path):
        self._watch_pending.add(Path(path).stem)
        self._watch_timer.start()

    def _external_reload(self):
        names, self._watch_pending = self._watch_pending, set()
        self._watch_config()
        for n in sorted(names):
            if n in config.FILES:
                self.status.showMessage(f"{n}.yaml changed: settings reloaded", 6000)
                self._on_file_saved(n)

    def reload_config(self):
        config.reload()
        self._watch_config()
        self._fill_profile_combo()
        self.config.reload_all()
        self._reread()

    def _fill_alerts(self, rep):
        al = rep.alerts
        self.alert_table.setRowCount(len(al))
        for r, a in enumerate(al):
            vals = [checks.en_val("nivel", a.nivel), checks.en_val("categoria", a.categoria), a.titulo, a.detalhe,
                    "" if a.t_ini is None else f"{a.t_ini / 60:.1f}", "" if a.t_fim is None else f"{a.t_fim / 60:.1f}"]
            for c, v in enumerate(vals):
                it = QtWidgets.QTableWidgetItem(v)
                it.setBackground(COR_LINHA.get(a.nivel, QtGui.QColor("white")))
                if c == 3:
                    it.setToolTip(v)
                self.alert_table.setItem(r, c, it)
        self.alert_table.resizeRowsToContents()

    def _zoom_alert(self, row, _col):
        a = self.current.alerts[row]
        if a.t_ini is None:
            return
        self.main.setCurrentIndex(0)
        self.tabs.setCurrentWidget(self.stack)
        self.stack.zoom(a.t_ini / 60, (a.t_fim or a.t_ini) / 60)

    def _summary_html(self, rep):
        e = rep.ensaio
        s = checks.summary(rep)
        rows = "".join(f"<tr><td>{html.escape(checks.EN_COLS.get(k, str(k)))}</td><td>{html.escape(str(v))}</td></tr>" for k, v in s.items())
        runs = "".join(f"<li>{r.codigo} {html.escape(r.nome)}: {'evaluated' if r.avaliada else '<i>not evaluated (' + html.escape(r.motivo or 'missing signals') + ')</i>'}"
                       f"{f' — {len(r.alertas)} alert(s)' if r.alertas else ''}</li>" for r in rep.runs)
        files = "".join(
            f"<tr><td><b>{html.escape(k)}</b></td><td>{html.escape(Path(v).name)}</td>"
            f"<td>{html.escape(e.syncs[k].describe() if k in e.syncs else 'main (time reference)')}</td></tr>"
            for k, v in e.fontes.items())
        cols = "".join(f"<tr><td>{html.escape(str(c.get('fonte', '')))}</td><td>{html.escape(str(c['coluna']))}</td>"
                       f"<td>{html.escape(str(c.get('sinal') or ''))}</td><td>{html.escape(str(c.get('origem', '')))}</td></tr>"
                       for c in e.columns)
        rec = e.receita or {}
        if e.dataset_unificado is not None:
            origem = (f"Unified dataset <code>{html.escape(e.dataset_unificado.name)}</code> "
                      f"({html.escape(ingest.resumo_receita(rec))})")
        else:
            origem = "<span style='color:#a65f00'>Test not imported: read directly from the source files</span>"
        desc = ""
        if rec.get("descricao"):
            desc += f"<p><b>Description:</b> {html.escape(str(rec['descricao']))}</p>"
        if rec.get("observacoes"):
            desc += ("<p><b>Notes:</b><br>" + html.escape(str(rec["observacoes"])).replace("\n", "<br>")
                     + "</p>")
        return f"""<h2>{html.escape(e.name)}</h2>
        <p>{origem}</p>{desc}
        <p>Check profile: <b>{html.escape(rep.perfil)}</b></p>
        <h3>Characteristics</h3><table border=1 cellspacing=0 cellpadding=3>{rows}</table>
        <h3>Data sources</h3><table border=1 cellspacing=0 cellpadding=3>
        <tr><th>Source</th><th>File</th><th>Alignment</th></tr>{files}</table>
        <h3>Rules</h3><ul>{runs}</ul>
        <h3>Columns and signals</h3><table border=1 cellspacing=0 cellpadding=3>
        <tr><th>Source</th><th>Column</th><th>Signal</th><th>How</th></tr>{cols}</table>"""

    # --- exportação
    def export_html(self):
        if self.current is None:
            return
        name = self.current.ensaio.name
        f, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Save report", str(Path.home() / f"{name}.html"),
                                                     "HTML (*.html)")
        if f:
            report.save_html(self.current, Path(f))
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(f))

    def export_excel(self):
        reps = [r for r in self.reports.values() if not isinstance(r, Exception)]
        if not reps:
            QtWidgets.QMessageBox.information(self, "Summary", "Open or check tests first ('Check all' button).")
            return
        f, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Save summary", str(Path.home() / "test_summary.xlsx"),
                                                     "Excel (*.xlsx)")
        if not f:
            return
        rs = pd.DataFrame([checks.summary(r) for r in reps])
        al = pd.DataFrame([{"ensaio": r.ensaio.name, **a.as_dict()} for r in reps for a in r.alerts])
        with pd.ExcelWriter(f) as xw:
            checks.em_ingles(rs).to_excel(xw, sheet_name="summary", index=False)
            checks.em_ingles(al).to_excel(xw, sheet_name="alerts", index=False)
        self.status.showMessage(f"Summary saved to {f}", 8000)

    def closeEvent(self, ev):
        if self.config.dirty:
            r = QtWidgets.QMessageBox.question(
                self, "Profile not saved",
                f"Profile '{self.config.session.prof.nome}' has unsaved changes. Quit anyway?")
            if r != QtWidgets.QMessageBox.Yes:
                ev.ignore()
                return
        if self._thread is not None:
            self._worker.stop()
            self._thread.quit()
            self._thread.wait(3000)
        super().closeEvent(ev)


def run_app(argv=None) -> int:
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(argv or sys.argv)
    app.setApplicationName("Test dashboard")
    config.load("signals")
    w = MainWindow()
    w.show()
    return app.exec()
