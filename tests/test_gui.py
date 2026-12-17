"""Teste rápido da interface (sem tela): três áreas, editores e gravação de arquivos."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")


def test_areas_build_and_profile_roundtrip(tmp_tests, isolated_config, monkeypatch):
    from PySide6 import QtCore

    from painel_ensaios import config, profiles, rules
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
    areas = [w.main.tabText(i) for i in range(w.main.count())]
    assert any("Tests" in a for a in areas) and any("Settings" in a for a in areas) \
        and any("Help" in a for a in areas)
    c = w.config
    names = [c.tabs.tabText(i) for i in range(c.tabs.count())]
    assert names == ["1. File reading", "2. Signals", "3. Profiles", "4. Checks", "5. Plots"]

    # nova regra pelo formulário: todo campo tem tooltip
    v = c.verif
    v.new_rule("faixa")
    for key, item in v._widgets.items():
        wid = item[0] if isinstance(item, tuple) else item
        if key in {f[0] for f in rules.fields("faixa")}:
            assert wid.toolTip(), key
    v._widgets["valor"][0].setText("duty_pct")
    v._widgets["max"][0].setText("10")
    v.test_current()
    assert "alert" in v.result.toPlainText()

    # editar o perfil (nome) e salvar
    c.perfis.ed_nome.setText("Meu perfil")
    c.perfis._edited()
    c.bar.save()
    assert profiles.get("Meu perfil") is not None and not c.dirty

    # YAML do perfil
    v.btn_yaml.click()
    assert "regras:" in v.yaml_edit.toPlainText()

    # arquivo de leitura: salvar grava a cópia do usuário
    tab = c.files["leitura"]
    tab.save()
    assert (config.user_dir() / "leitura.yaml").exists()

    w.main.setCurrentWidget(w.help)
    assert "data sources" in w.help.toPlainText().lower()
    assert "Value range" in w.help.toPlainText()
    assert "How it works" in "".join(b.text() for b in c.findChildren(QtWidgets.QAbstractButton))
    # importação: aba própria, gera o dataset unificado e marca a lista
    assert [w.right.tabText(i).strip() for i in range(w.right.count())] == ["📥  Import".strip(), "✅  Validation".strip()]
    QtWidgets.QMessageBox.question = staticmethod(lambda *a, **k: QtWidgets.QMessageBox.Yes)
    w.right.setCurrentWidget(w.importer)
    for _ in range(400):
        app.processEvents()
        if w.importer.imp is not None and w.importer._thread is None:
            break
        QtCore.QThread.msleep(25)
    assert w.importer.imp is not None
    w.importer.ed_desc.setText("Teste")
    w.importer.gerar()
    for _ in range(400):
        app.processEvents()
        if w.importer._thread is None:
            break
        QtCore.QThread.msleep(25)
    from painel_ensaios import ingest
    ref = w._selected_ref()
    assert ingest.existe(ref) and ingest.ler_receita(ref)["descricao"] == "Teste"
    assert w.table.item(w._row_of(ref.key), 1).text() == "✓"
    w.close()
