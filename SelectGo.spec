# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置：目录版（onedir），启动更快，适合常驻托盘的工具。"""

from PyInstaller.utils.hooks import collect_all

comtypes_datas, comtypes_binaries, comtypes_hidden = collect_all("comtypes")

a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=comtypes_binaries,
    datas=comtypes_datas + [("assets/icon.ico", "assets")],
    hiddenimports=comtypes_hidden,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "pytest", "PIL", "setuptools", "pydoc", "doctest"],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="SelectGo",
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
    icon="assets/icon.ico",
    version="assets/version_info.txt",
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="SelectGo",
)
