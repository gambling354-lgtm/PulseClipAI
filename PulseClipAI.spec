# -*- mode: python ; coding: utf-8 -*-
# Two bootloaders with one shared _internal directory. Worker has a console
# subsystem and explicit pipes (hidden by CREATE_NO_WINDOW); editor is GUI-only.
from pathlib import Path
import importlib.util
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules
root=Path(SPECPATH)
datas=[(str(root/'installer'/'pulseclip.ico'), 'assets'),(str(root/'installer'/'pulseclip.png'), 'assets')]
datas += [(str(root/'installer'/name), 'installer') for name in ('install_audio_model.ps1','audio_model_runner.py')]
binaries=[]
hidden=['pulseclip.studio_worker','pulseclip.speech_worker','pulseclip.studio','pulseclip.app']
if importlib.util.find_spec('faster_whisper'):
    for module in ('faster_whisper','ctranslate2','onnxruntime'):
        if importlib.util.find_spec(module):
            datas+=collect_data_files(module)
            binaries+=collect_dynamic_libs(module)
            hidden+=collect_submodules(module)
a=Analysis([str(root/'entrypoint.py')],pathex=[str(root)],binaries=binaries,datas=datas,hiddenimports=hidden,
           hookspath=[],hooksconfig={},runtime_hooks=[],excludes=[],noarchive=False)
pyz=PYZ(a.pure)
common=dict(exclude_binaries=True,debug=False,bootloader_ignore_signals=False,strip=False,upx=False,
            icon=str(root/'installer'/'pulseclip.ico'),contents_directory='_internal')
app=EXE(pyz,a.scripts,[],name='PulseClipAI',console=False,**common)
worker=EXE(pyz,a.scripts,[],name='PulseClipWorker',console=True,**common)
coll=COLLECT(app,worker,a.binaries,a.datas,strip=False,upx=False,name='PulseClipAI')
