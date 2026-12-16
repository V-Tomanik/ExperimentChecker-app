# -*- mode: python ; coding: utf-8 -*-
# Gera o executável:  pyinstaller packaging/painel.spec --noconfirm
import os
import sys
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

datas = collect_data_files("painel_ensaios", includes=["config/*.yaml", "config/perfis/*.yaml"])
datas += collect_data_files("plotly")
datas += collect_data_files("tzdata")
hidden = collect_submodules("plotly.graph_objs") + collect_submodules("plotly.validators") + \
    collect_submodules("matio") + collect_submodules("tzdata") + ["pyqtgraph.graphicsItems.ViewBox.axisCtrlTemplate_pyside6",
    "pyqtgraph.graphicsItems.PlotItem.plotConfigTemplate_pyside6", "pyqtgraph.imageview.ImageViewTemplate_pyside6"]

a = Analysis(
    [os.path.join(SPECPATH, "launcher.py")],
    pathex=[os.path.join(SPECPATH, "..", "src")],
    datas=datas,
    hiddenimports=hidden,
    excludes=["tkinter", "matplotlib", "IPython", "jupyter", "PyQt5", "PyQt6", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="PainelEnsaios",
    console=False,
    disable_windowed_traceback=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="PainelEnsaios")
if sys.platform == "darwin":
    app = BUNDLE(coll, name="PainelEnsaios.app", bundle_identifier="es.upv.cmt.painelensaios",
                 info_plist={"NSHighResolutionCapable": True, "CFBundleShortVersionString": "0.1.0"})
