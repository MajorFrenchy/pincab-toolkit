# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['/home/mf/Pincab toolset/tk/pincab_toolset_tk.py'],
    pathex=[],
    binaries=[],
    datas=[('/home/mf/Pincab toolset/tk/../assets', 'assets'), ('/home/mf/Pincab toolset/tk/../firmwares', 'firmwares'), ('/home/mf/Downloads/PinscapePico-v1.0.1-20260120/PinscapePico-pico.uf2', 'firmwares/pico')],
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
    icon=['/home/mf/Pincab toolset/assets/AledCabMaker.png'],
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
