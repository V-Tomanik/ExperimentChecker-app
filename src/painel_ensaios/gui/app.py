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
            tit += (f"<span style='color:#999; font-size:8pt'>  (nome desconhecido: "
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
            self.plots[-1].setLabel("bottom", "Tempo (min)")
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
        self.filter = QtWidgets.QLineEdit(placeholderText="filtrar sinais…")
        self.list = QtWidgets.QListWidget()
        left.addWidget(self.filter)
        left.addWidget(self.list)
        w = QtWidgets.QWidget()
        w.setLayout(left)
        w.setMaximumWidth(300)
        self.plot = pg.PlotWidget()
        self.plot.showGrid(x=True, y=True, alpha=0.25)
        self.plot.addLegend()
        self.plot.setLabel("bottom", "Tempo (min)")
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
        self.setWindowTitle("Abrir ensaios")
        self.setMinimumWidth(620)
        lay = QtWidgets.QVBoxLayout(self)
        row = QtWidgets.QHBoxLayout()
        self.ed = QtWidgets.QLineEdit(folder)
        b = QtWidgets.QPushButton("Escolher…")
        b.clicked.connect(self._browse)
        row.addWidget(QtWidgets.QLabel("Pasta:"))
        row.addWidget(self.ed, 1)
        row.addWidget(b)
        lay.addLayout(row)
        self.chk = QtWidgets.QCheckBox("Cada pasta com arquivos de dados é um ensaio (junta os arquivos dela)")
        self.chk.setChecked(por_pasta)
        self.chk.setToolTip("Marcado: todos os .csv/.mat de uma pasta formam um ensaio (ex. a032: LabVIEW + logger + "
                            "Orion + fonte), sincronizados e unidos num dataset único.\n"
                            "Desmarcado: cada arquivo de dados é um ensaio sozinho (ex. HIL_v2).")
        lay.addWidget(self.chk)
        info = QtWidgets.QLabel(
            "As subpastas também são lidas. Cada arquivo é ligado a uma <i>fonte de dados</i> pelo nome "
            "(Configuração › Leitura de arquivos). Quando o mesmo arquivo existe em .csv e .mat, fica o .csv.")
        info.setWordWrap(True)
        info.setStyleSheet("color:#555")
        lay.addWidget(info)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(QtWidgets.QLabel("Perfil de verificação:"))
        self.cmb = QtWidgets.QComboBox()
        self.cmb.setToolTip("Conjunto de regras usado nestes ensaios (Configuração › Perfis)")
        for p in profiles.list_profiles():
            if not p.erros:
                self.cmb.addItem(p.nome, p.nome)
                self.cmb.setItemData(self.cmb.count() - 1, p.descricao, QtCore.Qt.ToolTipRole)
        i = self.cmb.findData(perfil)
        self.cmb.setCurrentIndex(max(0, i))
        row.addWidget(self.cmb, 1)
        lay.addLayout(row)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        bb.button(QtWidgets.QDialogButtonBox.Ok).setText("Abrir")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _browse(self):
        d = QtWidgets.QFileDialog.getExistingDirectory(self, "Pasta com os ensaios", self.ed.text())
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
    COLS = ["Ensaio", "Importado", "Fontes", "Erros", "Avisos", "Duração (min)"]

    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"Painel de ensaios térmicos v{__version__}")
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
        act("📂 Abrir pasta…", self.choose_folder, "Escolhe a pasta com os ensaios (só os nomes são lidos agora)")
        act("📥 Importar todos", self.import_all, "Gera o dataset unificado de todos os ensaios da lista "
            "(alinhamento automático, ou a receita salva de cada ensaio)")
        act("🔍 Verificar todos", self.check_all, "Lê e verifica todos os ensaios da lista")
        act("💾 Relatório HTML", self.export_html, "Salva gráficos e alertas do ensaio aberto num HTML interativo")
        act("📊 Resumo Excel", self.export_excel, "Uma linha por ensaio verificado e uma aba com todos os alertas")
        self.cmb_perfil = QtWidgets.QComboBox()
        self.cmb_perfil.setMinimumWidth(200)
        self.cmb_perfil.setToolTip("Perfil de verificação usado em todos os ensaios da lista. Mudar refaz as "
                                   "verificações sem reler os arquivos.")
        self.cmb_perfil.activated.connect(lambda _: self.rerun_checks())
        self._fill_profile_combo()

        mb = self.menuBar()
        m = mb.addMenu("Arquivo")
        m.addAction("Abrir pasta de ensaios…", self.choose_folder)
        m.addAction("Relatório HTML do ensaio aberto…", self.export_html)
        m.addAction("Resumo Excel…", self.export_excel)
        m.addSeparator()
        m.addAction("Sair", self.close)
        m = mb.addMenu("Configuração")
        m.addAction("Pasta de configuração…", self.choose_config_dir)
        m.addAction("Abrir a pasta de configuração", self.open_config_dir)
        m.addAction("Recarregar configuração", self.reload_config)
        m = mb.addMenu("Ajuda")
        m.addAction("Guia do app", lambda: self.main.setCurrentWidget(self.help))

        split = QtWidgets.QSplitter()
        pl.addWidget(split, 1)
        left = QtWidgets.QWidget()
        ll = QtWidgets.QVBoxLayout(left)
        ll.setContentsMargins(4, 4, 4, 4)
        self.lbl_root = QtWidgets.QLabel("Nenhuma pasta aberta")
        self.lbl_root.setWordWrap(True)
        self.filter = QtWidgets.QLineEdit(placeholderText="filtrar ensaios (ex. a03, HIL)…")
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
        self.alert_table.setHorizontalHeaderLabels(["Nível", "Categoria", "Título", "Detalhe", "Início (min)", "Fim (min)"])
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
        self.tabs.addTab(self.stack, "Gráficos")
        self.tabs.addTab(self.alert_table, "Alertas")
        self.tabs.addTab(self.summary, "Resumo")
        self.tabs.addTab(self.explorer, "Explorar sinais")
        for i, t in enumerate(["Gráficos empilhados com o mesmo eixo de tempo; faixas = trechos com erro/aviso",
                               "Lista de alertas; duplo clique leva ao trecho nos gráficos",
                               "Características, fontes de dados e alinhamento, regras avaliadas e colunas",
                               "Escolha livre de sinais num gráfico"]):
            self.tabs.setTabToolTip(i, t)
        self.importer = ImportPanel()
        self.importer.gerado.connect(self._on_imported)
        self.importer.mensagem.connect(lambda m: self.status.showMessage(m, 8000))
        self.right = QtWidgets.QTabWidget()
        self.right.setStyleSheet("QTabWidget#right > QTabBar::tab { padding: 6px 18px; font-weight: bold; }")
        self.right.setObjectName("right")
        self.right.addTab(self.importer, "📥  Importação")
        val = QtWidgets.QWidget()
        vl = QtWidgets.QVBoxLayout(val)
        vl.setContentsMargins(0, 4, 0, 0)
        bar = QtWidgets.QHBoxLayout()
        bar.addWidget(QtWidgets.QLabel("Perfil de verificação:"))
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
        self.right.addTab(val, "✅  Validação")
        self.right.setTabToolTip(0, "Junta as fontes de dados do ensaio no dataset unificado (alinhamento, cortes, "
                                    "descrição e observações)")
        self.right.setTabToolTip(1, "Verificações sobre o dataset unificado: gráficos, alertas, resumo e sinais")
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
        self.main.addTab(page, "🧪  Ensaios")
        self.main.addTab(self.config, "⚙  Configuração")
        self.main.addTab(self.help, "❓  Ajuda")
        self.main.setTabToolTip(0, "Abrir e verificar ensaios: gráficos, alertas, resumo e sinais")
        self.main.setTabToolTip(1, "Perfis, verificações (regras), sinais, leitura de arquivos e gráficos")
        self.main.setTabToolTip(2, "Guia de uso, formatos, tipos de regra e funções das expressões")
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
        self.status.showMessage("Abra a pasta com os ensaios (Pump Tests, DETEBAT Tests, HIL…)")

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
        modo = "cada pasta com dados é um ensaio" if por_pasta else "cada arquivo é um ensaio"
        self.lbl_root.setText(f"<b>{html.escape(str(root))}</b><br>{len(self.refs)} ensaio(s) · {modo}")
        self.table.setRowCount(len(self.refs))
        for r, ref in enumerate(self.refs):
            name = QtWidgets.QTableWidgetItem(ref.name)
            name.setToolTip(str(ref.folder) + "\n" + "\n".join(f.name for f in ref.files))
            name.setData(QtCore.Qt.UserRole, ref.key)
            self.table.setItem(r, 0, name)
            for c in range(1, len(self.COLS)):
                self.table.setItem(r, c, QtWidgets.QTableWidgetItem(""))
            self._mark_imported(r, ref)
        self.status.showMessage(f"{len(self.refs)} ensaio(s) encontrados. Clique num ensaio para abrir.")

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
            it.setToolTip("Sem dataset unificado: a validação lê os arquivos das fontes direto")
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
        box.setWindowTitle("Importar todos")
        box.setText(f"{len(self.refs)} ensaio(s) na lista, {len(novos)} ainda sem dataset unificado.")
        box.setInformativeText("Cada ensaio usa o alinhamento automático ou, se já foi importado, a receita "
                               "salva (ajustes, cortes, descrição). Os arquivos das fontes não são alterados.")
        b_novos = box.addButton(f"Só os não importados ({len(novos)})", QtWidgets.QMessageBox.AcceptRole)
        b_todos = box.addButton(f"Todos ({len(self.refs)})", QtWidgets.QMessageBox.DestructiveRole)
        box.addButton("Cancelar", QtWidgets.QMessageBox.RejectRole)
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
                say(f"[{i}/{len(refs)}] Importando {ref.name}")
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
        msg = f"{len(refs) - len(falhas)} de {len(refs)} ensaio(s) importados."
        if falhas:
            QtWidgets.QMessageBox.warning(self, "Importar todos", msg + "\n\nFalhas:\n" + "\n".join(falhas[:30]))
        self.status.showMessage(msg, 10000)
        self.importer.imp = None
        self._refresh_right()

    def check_all(self):
        if self.refs:
            self._run(self.refs, show=False)

    def _run(self, refs, show):
        if self._thread is not None:
            self.status.showMessage("Aguarde: ainda carregando…")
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
        self.status.showMessage("Pronto.", 5000)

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
                self.summary.setHtml(f"<h2>{html.escape(ref.name)}</h2><p><b>Não foi possível ler o ensaio:</b> "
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
        self.status.showMessage(f"{e.name}: {len(e.df)} amostras, lido em {e.load_seconds:.1f} s", 8000)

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
        keep = keep or self.cmb_perfil.currentData() or self.settings.value("perfil", "Padrão")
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
                f"⚠ {n} arquivo(s) de perfil antigo(s) com erros na sua pasta de configuração. "
                "<a href='#'>Ver e resolver…</a>" if n else "")
        i = self.cmb_perfil.findData(keep)
        if i < 0:
            i = self.cmb_perfil.findData("Padrão")
        self.cmb_perfil.setCurrentIndex(max(0, i))

    def _profile_problems(self):
        ruins = getattr(self, "_ruins", [])
        if not ruins:
            return
        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle("Perfis com erros")
        dlg.resize(760, 460)
        lay = QtWidgets.QVBoxLayout(dlg)
        txt = QtWidgets.QTextBrowser()
        partes = ["<p>Estes arquivos de perfil estão na <b>sua pasta de configuração</b> e usam regras ou funções "
                  "que não existem nesta versão do app (normalmente é uma cópia do Padrão salva por uma versão "
                  "antiga). Por isso não aparecem na lista. O perfil <b>Padrão</b> do app continua funcionando.</p>"
                  "<p>Se você não mudou nada de importante nele, <b>exclua</b> o arquivo. Se mudou, abra em "
                  "Configuração › Perfis e corrija as regras listadas.</p>"]
        for p in ruins:
            partes.append(f"<h3>{html.escape(p.nome)}</h3><p><code>{html.escape(str(p.path))}</code></p><ul>"
                          + "".join(f"<li>{html.escape(e)}</li>" for e in p.erros[:40]) + "</ul>")
        txt.setHtml("".join(partes))
        lay.addWidget(txt)
        bb = QtWidgets.QDialogButtonBox()
        b_del = bb.addButton("Excluir esse(s) arquivo(s)", QtWidgets.QDialogButtonBox.DestructiveRole)
        b_open = bb.addButton("Abrir em Configuração › Perfis", QtWidgets.QDialogButtonBox.ActionRole)
        bb.addButton("Fechar", QtWidgets.QDialogButtonBox.RejectRole)
        lay.addWidget(bb)
        bb.rejected.connect(dlg.reject)

        def excluir():
            ok = QtWidgets.QMessageBox.question(
                dlg, "Excluir", "Excluir " + ", ".join(str(p.path.name) for p in ruins) + "?\n"
                "O perfil Padrão do app continua disponível.")
            if ok != QtWidgets.QMessageBox.Yes:
                return
            for p in ruins:
                try:
                    profiles.delete(p)
                except OSError as ex:
                    QtWidgets.QMessageBox.warning(dlg, "Excluir", f"Não foi possível excluir {p.path}: {ex}")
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
        self.status.showMessage("Verificações refeitas com o perfil escolhido.", 6000)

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
            self, "Pasta de configuração (perfis e arquivos .yaml)", str(config.user_dir()))
        if not d:
            return
        self.settings.setValue("pasta_config", d)
        config.set_user_dir(Path(d))
        self.reload_config()
        self.status.showMessage(f"Pasta de configuração: {d}", 8000)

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
                self.status.showMessage(f"{n}.yaml mudou: configuração recarregada", 6000)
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
            vals = [a.nivel, a.categoria, a.titulo, a.detalhe,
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
        rows = "".join(f"<tr><td>{html.escape(str(k))}</td><td>{html.escape(str(v))}</td></tr>" for k, v in s.items())
        runs = "".join(f"<li>{r.codigo} {html.escape(r.nome)}: {'avaliada' if r.avaliada else '<i>não avaliada (' + html.escape(r.motivo or 'faltam sinais') + ')</i>'}"
                       f"{f' — {len(r.alertas)} alerta(s)' if r.alertas else ''}</li>" for r in rep.runs)
        files = "".join(
            f"<tr><td><b>{html.escape(k)}</b></td><td>{html.escape(Path(v).name)}</td>"
            f"<td>{html.escape(e.syncs[k].describe() if k in e.syncs else 'principal (referência de tempo)')}</td></tr>"
            for k, v in e.fontes.items())
        cols = "".join(f"<tr><td>{html.escape(str(c.get('fonte', '')))}</td><td>{html.escape(str(c['coluna']))}</td>"
                       f"<td>{html.escape(str(c.get('sinal') or ''))}</td><td>{html.escape(str(c.get('origem', '')))}</td></tr>"
                       for c in e.columns)
        rec = e.receita or {}
        if e.dataset_unificado is not None:
            origem = (f"Dataset unificado <code>{html.escape(e.dataset_unificado.name)}</code> "
                      f"({html.escape(ingest.resumo_receita(rec))})")
        else:
            origem = "<span style='color:#a65f00'>Ensaio não importado: lido direto dos arquivos das fontes</span>"
        desc = ""
        if rec.get("descricao"):
            desc += f"<p><b>Descrição:</b> {html.escape(str(rec['descricao']))}</p>"
        if rec.get("observacoes"):
            desc += ("<p><b>Observações:</b><br>" + html.escape(str(rec["observacoes"])).replace("\n", "<br>")
                     + "</p>")
        return f"""<h2>{html.escape(e.name)}</h2>
        <p>{origem}</p>{desc}
        <p>Perfil de verificação: <b>{html.escape(rep.perfil)}</b></p>
        <h3>Características</h3><table border=1 cellspacing=0 cellpadding=3>{rows}</table>
        <h3>Fontes de dados</h3><table border=1 cellspacing=0 cellpadding=3>
        <tr><th>Fonte</th><th>Arquivo</th><th>Alinhamento</th></tr>{files}</table>
        <h3>Regras</h3><ul>{runs}</ul>
        <h3>Colunas e sinais</h3><table border=1 cellspacing=0 cellpadding=3>
        <tr><th>Fonte</th><th>Coluna</th><th>Sinal</th><th>Como</th></tr>{cols}</table>"""

    # --- exportação
    def export_html(self):
        if self.current is None:
            return
        name = self.current.ensaio.name
        f, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Salvar relatório", str(Path.home() / f"{name}.html"),
                                                     "HTML (*.html)")
        if f:
            report.save_html(self.current, Path(f))
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(f))

    def export_excel(self):
        reps = [r for r in self.reports.values() if not isinstance(r, Exception)]
        if not reps:
            QtWidgets.QMessageBox.information(self, "Resumo", "Abra ou verifique ensaios primeiro (botão 'Verificar todos').")
            return
        f, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Salvar resumo", str(Path.home() / "resumo_ensaios.xlsx"),
                                                     "Excel (*.xlsx)")
        if not f:
            return
        rs = pd.DataFrame([checks.summary(r) for r in reps])
        al = pd.DataFrame([{"ensaio": r.ensaio.name, **a.as_dict()} for r in reps for a in r.alerts])
        with pd.ExcelWriter(f) as xw:
            rs.to_excel(xw, sheet_name="resumo", index=False)
            al.to_excel(xw, sheet_name="alertas", index=False)
        self.status.showMessage(f"Resumo salvo em {f}", 8000)

    def closeEvent(self, ev):
        if self.config.dirty:
            r = QtWidgets.QMessageBox.question(
                self, "Perfil não salvo",
                f"O perfil '{self.config.session.prof.nome}' tem mudanças não salvas. Sair assim mesmo?")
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
    app.setApplicationName("Painel de ensaios")
    config.load("signals")
    w = MainWindow()
    w.show()
    return app.exec()
