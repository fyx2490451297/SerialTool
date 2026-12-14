from pathlib import Path

root = Path(SPECPATH)

analysis = Analysis(
    [str(root / "src" / "serialtool" / "app.py")],
    pathex=[str(root / "src")],
    binaries=[],
    datas=[(str(root / "src" / "serialtool" / "ui" / "assets"), "serialtool/ui/assets")],
    hiddenimports=["PyQt6.QtSvg"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["serial.urlhandler", "PyQt5", "PySide2", "PySide6"],
    noarchive=False,
)
archive = PYZ(analysis.pure)
exe = EXE(
    archive,
    analysis.scripts,
    analysis.binaries,
    analysis.datas,
    [],
    name="SerialTool",
    icon=str(root / "src" / "serialtool" / "ui" / "assets" / "app-icon.ico"),
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
)
