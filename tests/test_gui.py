"""Teste rápido da interface (sem tela): abas novas montam e funcionam."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")


def test_tabs_build_and_profile_roundtrip(tmp_tests, isolated_config):
    from PySide6 import QtCore

    from painel_ensaios import profiles
    from painel_ensaios.gui.app import MainWindow
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    QtCore.QSettings("UPV-CMT", "PainelEnsaios").clear()
    w = MainWindow()
    w.open_folder(tmp_tests)
    w.table.selectRow(0)
    for _ in range(400):
        app.processEvents()
        if w._thread is None and w.current is not None:
            break
        QtCore.QThread.msleep(25)
    assert w.current is not None
    names = [w.tabs.tabText(i) for i in range(w.tabs.count())]
    assert {"Verificações", "Mapeamento", "Ajuda"} <= set(names)
    v = w.verif
    v.new_rule("faixa")
    v._widgets["f:valor"][0].setText("duty_pct")
    v._widgets["f:max"][0].setText("10")
    v.test_current()
    assert "alerta" in v.result.toPlainText()
    v.ed_nome.setText("Meu perfil")
    v._props_changed()
    v.save()
    assert profiles.get("Meu perfil") is not None and not v.dirty
    w.tabs.setCurrentWidget(w.help)
    assert "Média móvel do calor" in w.help.toPlainText()
    assert w.mapa.table.rowCount() > 10
    w.close()
