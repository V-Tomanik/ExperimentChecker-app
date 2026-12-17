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

    COLS = ["Usar", "Fonte", "Arquivo", "Início (relógio)", "Automático (s)", "Ajuste manual (s)",
            "Deslocamento (s)", "Como foi alinhada"]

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
            "A <b>importação</b> junta os arquivos do ensaio (uma tabela por <i>fonte de dados</i>) num "
            "<b>dataset unificado</b>, gravado na própria pasta do ensaio: <code>&lt;ensaio&gt;_unifiedDataset"
            ".csv</code> (usado pela Validação), <code>.mat</code> (MATLAB) e <code>.yaml</code> (receita).",
            "<ol style='margin:0'><li>Escolha a <i>Fonte principal</i>: a referência de tempo do dataset "
            "(padrão: a da receita ou a marcada em Configuração › Leitura).</li><li>Cada fonte é alinhada pela variação de V_mod (ou da vazão) comparada com a principal ou "
            "com outra fonte já alinhada; sem sinal em comum, vale o relógio dos arquivos (coluna <i>Automático</i>). "
            "Confira nos gráficos (tensão em cima, |corrente| de carga/descarga embaixo) e corrija em "
            "<i>Ajuste manual</i> se precisar.</li>"
            "<li>Arraste a faixa cinza (ou use Início/Fim) para cortar o começo e o fim do ensaio. O tempo do "
            "dataset começa em zero no corte.</li>"
            "<li>Todas as fontes são reamostradas no <i>Passo</i> (interpolação linear) e unidas, com os nomes "
            "originais das colunas. Coluna repetida em duas fontes ganha o nome da fonte no fim.</li>"
            "<li>Descrição, observações, cortes e ajustes ficam na receita e voltam ao reimportar.</li></ol>",
            aberto=False))

        self.lbl = QtWidgets.QLabel("Escolha um ensaio na lista.")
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
        self.btn_avisos.setToolTip("Clique para mostrar ou ocultar os avisos do alinhamento")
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
        gb = QtWidgets.QGroupBox("Ensaio")
        form = QtWidgets.QFormLayout(gb)
        self.ed_desc = QtWidgets.QLineEdit()
        self.ed_desc.setPlaceholderText("ex. Descarga 1C a 30 °C, fluido a 10 °C, 10 L/min")
        self.ed_desc.setToolTip("Descrição curta do ensaio. Fica na receita (.yaml) e aparece na Validação.")
        self.ed_obs = QtWidgets.QPlainTextEdit()
        self.ed_obs.setPlaceholderText("Observações: o que aconteceu, problemas, o que conferir…")
        self.ed_obs.setToolTip("Texto livre. Fica na receita (.yaml) e aparece na Validação.")
        self.ed_obs.setMaximumHeight(70)
        form.addRow("Descrição:", self.ed_desc)
        form.addRow("Observações:", self.ed_obs)
        tl.addWidget(gb)

        gb = QtWidgets.QGroupBox("Fontes de dados e alinhamento")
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
        tips = ["Desmarque para deixar a fonte fora do dataset",
                "Nome da fonte de dados (Configuração › Leitura de arquivos)",
                "Arquivo lido para esta fonte",
                "Início pelo relógio do arquivo (LabVIEW sem data: estimado)",
                "Deslocamento calculado: tempo da fonte + deslocamento = tempo da principal",
                "Correção manual somada ao automático (positivo = a fonte vai para a direita no gráfico)",
                "Automático + ajuste manual",
                "Como o alinhamento automático foi obtido"]
        for c, t in enumerate(tips):
            self.table.horizontalHeaderItem(c).setToolTip(t)
        self.table.itemChanged.connect(self._on_item)
        gl.addWidget(self.table)

        row = QtWidgets.QHBoxLayout()
        row.addWidget(QtWidgets.QLabel("Fonte principal:"))
        self.cmb_principal = QtWidgets.QComboBox()
        self.cmb_principal.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToContents)
        self.cmb_principal.setToolTip(
            "Fonte usada como referência de tempo: as outras são alinhadas com ela e os cortes ficam no "
            "tempo dela. Ao trocar, o alinhamento é recalculado e os cortes e ajustes manuais são zerados.\n"
            "Padrão: a da receita; sem receita, a marcada como principal em Configuração › Leitura.")
        self.cmb_principal.activated.connect(self._trocar_principal)
        row.addWidget(self.cmb_principal)
        row.addSpacing(16)
        row.addWidget(QtWidgets.QLabel("Conferir com:"))
        self.cmb_sinal = QtWidgets.QComboBox()
        self.cmb_sinal.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToContents)
        self.cmb_sinal.setMinimumContentsLength(22)
        self.cmb_sinal.setToolTip("Sinal mostrado no gráfico para conferir o alinhamento (o mesmo em todas as fontes)")
        self.cmb_sinal.currentIndexChanged.connect(lambda _: self._plot())
        row.addWidget(self.cmb_sinal)
        row.addSpacing(16)
        self.sp_passo = _spin(0.01, 3600, 2, " s", "Passo do dataset unificado (reamostragem linear)")
        self.sp_ini = _spin(-1e7, 1e7, 1, " s", "Corte de início, no tempo da fonte principal")
        self.sp_fim = _spin(-1e7, 1e7, 1, " s", "Corte de fim, no tempo da fonte principal")
        for lab, w in (("Passo:", self.sp_passo), ("Início:", self.sp_ini), ("Fim:", self.sp_fim)):
            row.addWidget(QtWidgets.QLabel(lab))
            row.addWidget(w)
        b = QtWidgets.QPushButton("Ensaio inteiro")
        b.setToolTip("Corte do início ao fim da fonte principal")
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
        self.plot_i.setLabel("bottom", "Tempo da fonte principal (min)")
        self.plot_i.setXLink(self.plot)
        self.region_i = pg.LinearRegionItem(brush=pg.mkBrush(120, 120, 120, 40), movable=False)
        self.region_i.setZValue(-10)
        graf.addWidget(self.plot)
        graf.addWidget(self.plot_i)
        graf.setSizes([300, 200])
        split.addWidget(graf)
        split.setSizes([330, 500])

        row = QtWidgets.QHBoxLayout()
        self.btn_auto = QtWidgets.QPushButton("↺ Zerar ajustes manuais")
        self.btn_auto.setToolTip("Volta ao alinhamento automático (ajustes = 0)")
        self.btn_auto.clicked.connect(self._zerar)
        self.btn_reler = QtWidgets.QPushButton("⟳ Reler arquivos")
        self.btn_reler.setToolTip("Lê de novo as fontes e recalcula o alinhamento automático")
        self.btn_reler.clicked.connect(lambda: self.analisar(force=True))
        self.btn_gerar = QtWidgets.QPushButton("💾 Gerar dataset unificado")
        self.btn_gerar.setToolTip("Grava <ensaio>_unifiedDataset.csv, .mat e .yaml na pasta do ensaio")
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
            self.lbl.setText("Escolha um ensaio na lista.")
            return
        p = ingest.caminhos(self.ref)
        if p["csv"].is_file():
            rec = ingest.ler_receita(self.ref)
            st = (f"✅ Dataset unificado: <code>{html.escape(p['csv'].name)}</code> "
                  f"({html.escape(ingest.resumo_receita(rec)) or 'sem receita'})")
        else:
            st = "⚪ Ainda não importado"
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
        self._status("Lendo as fontes e calculando o alinhamento…")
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
            self._status(f"<span style='color:#b00'>Não foi possível ler as fontes: {html.escape(str(res))}</span>")
            self.btn_reler.setEnabled(True)
            return
        self.imp = res
        if manter is not None:
            res.descricao, res.observacoes, res.passo_s = manter
        self._fill()
        self._status()
        self._avisos()
        self._set_enabled(True)
        self.mensagem.emit(f"{ref.name}: {len(res.fontes)} fonte(s) lidas")

    def _avisos(self):
        """Atualiza a sanfona de avisos do alinhamento."""
        al = list(self.imp.alertas) if self.imp else []
        if not al:
            self.btn_avisos.hide()
            self.scr_avisos.hide()
            return
        n = len(al)
        self.btn_avisos.setText(f"{n} aviso{'s' if n > 1 else ''} do alinhamento: "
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
                it.setToolTip("Fonte principal: sempre usada")
            self.table.setItem(r, 0, it)
            cor = QtGui.QColor(CORES[r % len(CORES)])
            vals = [f.nome + (" (principal)" if f.principal else ""), f.path.name,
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
            sp = _spin(-1e7, 1e7, 1, " s", "Correção manual do alinhamento desta fonte")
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
            QtWidgets.QMessageBox.warning(self, "Importação", "O fim do corte deve ser depois do início.")
            return
        p = ingest.caminhos(imp.ref)
        if p["csv"].exists():
            ok = QtWidgets.QMessageBox.question(
                self, "Importação", f"{p['csv'].name} já existe. Substituir pelo novo dataset?")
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
            QtWidgets.QMessageBox.critical(self, "Importação", f"Não foi possível gravar o dataset:\n{res}")
            return
        self._status()
        self._avisos()
        self.mensagem.emit(f"Dataset unificado gravado: {res['csv']}")
        self.gerado.emit(ref)
