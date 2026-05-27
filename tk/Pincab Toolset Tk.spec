# -*- mode: python ; coding: utf-8 -*-

from pathlib import Path


ROOT_DIR = Path(SPEC).resolve().parent
PROJECT_DIR = ROOT_DIR.parent
PICO_UF2_PATH = PROJECT_DIR / "firmwares" / "pico" / "PinscapePico-pico.uf2"

datas = [
    (str(PROJECT_DIR / "assets"), "assets"),
    (str(PROJECT_DIR / "firmwares"), "firmwares"),
]
if PICO_UF2_PATH.is_file():
    datas.append((str(PICO_UF2_PATH), "firmwares/pico"))

a = Analysis(
    [str(ROOT_DIR / 'pincab_toolset_tk.py')],
    pathex=[],
    binaries=[],
    datas=datas,
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='Pincab Toolset Tk',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=[str(PROJECT_DIR / 'assets' / 'AledCabMaker.png')],
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='Pincab Toolset Tk',
)
