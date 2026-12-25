# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
import shutil
from PyInstaller.utils.hooks import collect_all
from PyInstaller.utils.hooks.tcl_tk import tcltk_info

# PyInstaller otherwise only warns and silently excludes the GUI module.
if not tcltk_info.available or not tcltk_info.data_files:
    raise RuntimeError(
        'Tcl/Tk is unavailable to the build process. '
        'Check tkinter and build with access to its Tcl/Tk libraries.'
    )

datas = []
binaries = []
hiddenimports = [
    'imageio_ffmpeg',
    'curl_cffi',
    'winotify',
    'pystray',
    'PIL',
    'PIL.Image',
    'PIL.ImageDraw',
    'PIL._imaging',
    '_tkinter',
    'boot_clean',
]
tmp_ret = collect_all('imageio_ffmpeg')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('yt_dlp')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('yt_dlp_ejs')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
# Include the challenge runtime in the single-file app for normal desktop use.
node_runtime = shutil.which('node')
if not node_runtime:
    raise RuntimeError('Node.js is required to build YouTube challenge support.')
binaries.append((node_runtime, 'runtimes'))
tmp_ret = collect_all('curl_cffi')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('pystray')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
tmp_ret = collect_all('PIL')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]

ext_dir = Path('browser-extension')
if ext_dir.is_dir():
    for file in ext_dir.rglob('*'):
        if file.is_file() and file.name != 'extension.pem':
            datas.append((str(file), str(Path('browser-extension') / file.relative_to(ext_dir).parent)))


assets_dir = Path('assets')
if assets_dir.is_dir():
    for file in assets_dir.iterdir():
        if file.is_file() and file.suffix.lower() in {'.png', '.ico'}:
            datas.append((str(file), 'assets'))

a = Analysis(
    ['app.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=['rthook_tubesave.py'],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='TubeSave',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='assets/tubesave.ico',
)
