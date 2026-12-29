# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
from PyInstaller.utils.hooks import collect_dynamic_libs, collect_submodules

# 只收录运行所需文件。禁止将使用者的 AppData/config.json、日志、调试截图或旧升级器打入包中。
data = [
    ("AppData/ocr_replacements.json", "AppData"),
    ("app/modules/onnxocr/models/ppocrv5", "app/modules/onnxocr/models/ppocrv5"),
    ("THIRD_PARTY.md", "."),
    ("docs/help.md", "docs"),
    ("docs/developer.md", "docs"),
    ("docs/HANDOFF.md", "docs"),
    ("docs/OPERATIVES.md", "docs"),
    ("docs/OPERATIVE_RELEASES.md", "docs"),
    ("先检查窗口.cmd", "."),
    ("检查任务标签.cmd", "."),
    ("LICENSE", "."),
    ("README.md", "."),
    ("update_data.txt", "."),
]
for path in Path("app/resource/images").rglob("*"):
    if path.is_file() and path.suffix.lower() in {".ico", ".png", ".jpg", ".svg"}:
        if not path.name.startswith("test") and "help" not in path.parts:
            data.append((str(path), str(path.parent)))

a = Analysis(
    ["SAA.py"],
    binaries=collect_dynamic_libs("onnxruntime"),
    datas=data,
    hiddenimports=collect_submodules("winrt"),
    excludes=["pytest", "tkinter.test"],
)
# 只处理静态截图，无需随程序分发 OpenCV 的视频解码插件。
a.binaries = [item for item in a.binaries if "opencv_videoio_ffmpeg" not in item[0].lower()]
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [], exclude_binaries=True, name="SAA-Daily", console=False,
    strip=False, upx=False, icon="app/resource/images/logo.ico", contents_directory=".",
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="SAA-Daily")
