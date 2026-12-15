from pathlib import Path
from PyInstaller.utils.hooks import collect_all

root = Path(SPECPATH).parent
datas, binaries, hidden = [], [], []
for package in ["moonshine_voice", "pycaw", "keyring"]:
    data, libs, modules = collect_all(package)
    datas.extend(data)
    binaries.extend(libs)
    hidden.extend(modules)
analysis = Analysis([str(root / "packaging/native_worker.py")], pathex=[str(root)],
                    datas=datas, binaries=binaries, hiddenimports=hidden,
                    excludes=["PySide6", "nvidia", "faster_whisper", "fastapi", "uvicorn", "torch"])
pyz = PYZ(analysis.pure)
exe = EXE(pyz, analysis.scripts, [], exclude_binaries=True,
          name="DaListenerWorker", console=True, upx=False)
app = COLLECT(exe, analysis.binaries, analysis.datas, name="worker", upx=False)
