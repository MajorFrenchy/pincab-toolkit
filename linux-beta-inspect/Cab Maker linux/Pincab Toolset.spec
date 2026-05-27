# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_submodules

hidden_esptool = collect_submodules("esptool")
a = Analysis(
    ['pincab_toolset.py'],
    pathex=['.', 'vendor'],
    binaries=[],
    datas=[('firmwares', 'firmwares'), ('assets', 'assets'), ('vendor-tools', 'vendor-tools')],
    hiddenimports=['pyftdi', 'pyftdi.gpio', 'usb', 'usb.core', 'usb.util', 'serial'] + hidden_esptool,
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
    name='Pincab Toolset',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    name='Pincab Toolset',
)
