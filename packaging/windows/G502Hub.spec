# PyInstaller spec for the Windows build: a one-folder app, G502Hub.exe with no console.
# Run through build.ps1, which makes G502Hub.ico and records the commit first.
# -*- mode: python -*-

from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files

HERE = Path(SPECPATH)
ROOT = HERE.parent.parent

datas = [
    (str(ROOT / "g502hub" / "gui" / "assets"), "g502hub/gui/assets"),
    (str(ROOT / "g502hub" / "gui" / "translations" / "zh_CN.qm"), "g502hub/gui/translations"),
]
datas += collect_data_files("soundcard")  # its WASAPI binding reads a C header at runtime

# Qt modules the app never touches; leaving them out saves ~150 MB
UNUSED_QT = ["Qt3DAnimation", "Qt3DCore", "Qt3DExtras", "Qt3DInput", "Qt3DLogic", "Qt3DRender",
             "QtBluetooth", "QtCharts", "QtDataVisualization", "QtDesigner", "QtGraphs", "QtHelp",
             "QtHttpServer", "QtLocation", "QtMultimedia", "QtMultimediaWidgets", "QtNfc", "QtOpenGL",
             "QtOpenGLWidgets", "QtPdf", "QtPdfWidgets", "QtPositioning", "QtQml", "QtQuick",
             "QtQuick3D", "QtQuickControls2", "QtQuickWidgets", "QtRemoteObjects", "QtScxml",
             "QtSensors", "QtSerialBus", "QtSerialPort", "QtSpatialAudio", "QtSql", "QtStateMachine",
             "QtSvgWidgets", "QtTest", "QtTextToSpeech", "QtUiTools", "QtWebChannel",
             "QtWebEngineCore", "QtWebEngineQuick", "QtWebEngineWidgets", "QtWebSockets", "QtWebView",
             "QtXml"]

a = Analysis(
    [str(HERE / "g502hub_launcher.py")],
    pathex=[str(ROOT)],
    datas=datas,
    hiddenimports=["hid", "soundcard", "g502hub.effects.winput", "g502hub.effects.winscreen"],
    excludes=["tkinter", "dbus_fast", "gi", "pytest", *(f"PySide6.{m}" for m in UNUSED_QT)],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [("X utf8_mode=1", None, "OPTION")],  # UTF-8 mode, as on Linux (the .bat's -X utf8)
    exclude_binaries=True,
    name="G502Hub",
    icon=str(HERE / "G502Hub.ico"),
    console=False,
    upx=False,
)
# The command line (g502hub info, receiver, ...) as a console program in the same folder
cli = Analysis([str(HERE / "g502hub_cli_launcher.py")], pathex=[str(ROOT)], hiddenimports=["hid"],
               excludes=["tkinter", "dbus_fast", "gi", "pytest", "PySide6", "numpy"])
cli_exe = EXE(PYZ(cli.pure), cli.scripts, [("X utf8_mode=1", None, "OPTION")], exclude_binaries=True,
              name="G502Hub-cli", icon=str(HERE / "G502Hub.ico"), console=True, upx=False)

coll = COLLECT(exe, a.binaries, a.datas, cli_exe, cli.binaries, cli.datas, name="G502Hub", upx=False)
