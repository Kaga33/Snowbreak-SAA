"""从发布环境离线收集许可。仅向指定的新目录写入，不扫描用户目录。"""

import argparse
import platform
import re
import ssl
import sys
from importlib import metadata
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
OCR_COMMIT = "0eb754ac6b378ab334a4f0b96f5a5ae4859b9993"
PYTHON_BUILD = "20260408"
PYTHON_LIBS = ("bzip2", "expat", "libffi", "liblzma", "mpdecimal", "openssl-1.1", "tcl", "zlib")
# 这些 wheel 未附原文。预存许可对应的上游版本见 THIRD_PARTY.md。
FALLBACKS = {
    "mouseinfo": ("0.1.3", "MouseInfo/LICENSE.txt"),
    "pygetwindow": ("0.0.9", "PyGetWindow/LICENSE.txt"),
    "winrt-runtime": ("3.2.1", "pywinrt/LICENSE"),
}
NOTICE = re.compile(
    r"(?:licen[cs]e|copying|notice|thirdpartynotices?|copyright)"
    r"(?:[._-](?:txt|md|rst|terms|apache|bsd|geos|win32|3rd-party\.txt))?",
    re.IGNORECASE,
)


def locked_packages():
    packages = {}
    for number, raw in enumerate((ROOT / "requirements-daily.lock").read_text("utf-8").splitlines(), 1):
        line = raw.partition("#")[0].strip()
        if not line:
            continue
        pin = re.fullmatch(r"([a-zA-Z0-9][\w.-]*)==([0-9][\w.+-]*)", line, re.ASCII)
        if not pin:
            raise ValueError(f"依赖锁第 {number} 行需要精确版本")
        name = re.sub(r"[-_.]+", "-", pin[1].lower())
        if name in packages:
            raise ValueError(f"重复锁定 {name}")
        packages[name] = pin[2]
    return packages


def package_notices(name, version, files):
    dist = metadata.distribution(name)
    if dist.version != version:
        raise ValueError(f"{name} 应为 {version}，实际为 {dist.version}")
    key = "winrt-runtime" if name.startswith("winrt-windows-") else name
    if key in FALLBACKS:
        expected, path = FALLBACKS[key]
        if version != expected:
            raise ValueError(f"请核对 {name} {version} 的预存许可")
        files[path] = (ROOT / "licenses" / path).read_bytes()
        return [path]

    # 除 dist-info 外，ONNX Runtime 的声明在包目录，部分科学计算库也有子模块许可。
    # 按 RECORD 取文件，优先保留 dist-info 的副本。只读许可文本，不复制包元数据。
    base = Path(dist.locate_file("")).resolve()
    entries = [f for f in dist.files or () if NOTICE.fullmatch(f.name)]
    paths, seen = [], set()
    for item in sorted(entries, key=lambda f: (not f.parts[0].endswith(".dist-info"), str(f))):
        if Path(item).anchor or ".." in item.parts:
            raise ValueError(f"{name} 的许可文件路径无效")
        origin = Path(item.locate()).resolve(strict=True)
        if not origin.is_relative_to(base):
            raise ValueError(f"{name} 的许可文件超出包目录")
        data = origin.read_bytes()
        if data in seen:
            continue
        seen.add(data)
        relative = PurePosixPath(item)
        if relative.parts[0].endswith(".dist-info"):
            relative = relative.relative_to(relative.parts[0])
            if relative.parts[0] == "licenses":
                relative = relative.relative_to("licenses")
        elif relative.parts[0] == name:
            relative = relative.relative_to(name)
        path = f"packages/{name}/{relative}"
        if path in files:
            raise ValueError(f"{name} 的许可文件重名")
        files[path] = data
        paths.append(path)
    if not paths:
        raise ValueError(f"{name} 缺少许可原文，请核对 wheel 和上游许可")
    return paths


def collect():
    from shapely import geos_version_string

    packages = locked_packages()
    if not ssl.OPENSSL_VERSION.startswith("OpenSSL 1.1.1"):
        raise ValueError("Python 的 OpenSSL 已变更，请先核对随包许可")
    base = Path(sys.base_prefix)
    files = {
        "CPython/LICENSE.txt": (base / "LICENSE.txt").read_bytes(),
        "CPython/Tk-license.terms": (base / "tcl/tk8.6/license.terms").read_bytes(),
        "OnnxOCR/LICENSE": (ROOT / "licenses/OnnxOCR/LICENSE").read_bytes(),
    }
    for lib in PYTHON_LIBS:
        path = f"python-build-standalone/LICENSE.{lib}.txt"
        files[path] = (ROOT / "licenses" / path).read_bytes()

    qt = packages["pyqt5-qt5"]
    python = platform.python_version()
    lines = [
        "# 随包许可和源码",
        "",
        "本目录列出 requirements-daily.lock 中的运行、测试和构建依赖，部分包仅供开发使用。",
        "上游来源、许可范围和动态库替换方法见[第三方说明](../THIRD_PARTY.md)。",
        "",
        (
            f"- [CPython {python} 源码](https://github.com/python/cpython/tree/v{python})"
            " · [许可](CPython/LICENSE.txt) · [Tk](CPython/Tk-license.terms)"
        ),
        (
            f"- [Python 构建及附带库](https://github.com/astral-sh/python-build-standalone/tree/{PYTHON_BUILD})"
            f" · [许可](python-build-standalone/) · {ssl.OPENSSL_VERSION.split()[1]} 版 OpenSSL"
        ),
        (
            f"- [Qt {qt} 源码](https://download.qt.io/archive/qt/{qt.rsplit('.', 1)[0]}/{qt}/single/)"
            " · [许可](packages/pyqt5-qt5/LICENSE)"
        ),
        (
            f"- [GEOS {geos_version_string} 源码](https://github.com/libgeos/geos/tree/{geos_version_string})"
            " · [许可](packages/shapely/LICENSE_GEOS)"
        ),
        (
            f"- [OnnxOCR 和 PP-OCRv5](https://github.com/jingsongliujing/OnnxOCR/tree/{OCR_COMMIT})"
            " · [许可](OnnxOCR/LICENSE)"
        ),
        "",
        "| 依赖 | 版本和发布文件 | 许可与声明 |",
        "| --- | --- | --- |",
    ]
    for name, version in sorted(packages.items()):
        paths = package_notices(name, version, files)
        links = " · ".join(f"[{PurePosixPath(p).name}]({p})" for p in paths)
        lines.append(f"| {name} | [{version}](https://pypi.org/project/{name}/{version}/#files) | {links} |")

    for key in (
        "packages/onnxruntime/ThirdPartyNotices.txt",
        "packages/opencv-python/LICENSE-3RD-PARTY.txt",
        "packages/pyqt5-qt5/LICENSE",
        "packages/shapely/LICENSE_GEOS",
    ):
        if key not in files:
            raise ValueError(f"缺少第三方声明 {key}")
    files["INDEX.md"] = ("\n".join(lines) + "\n").encode("utf-8")
    for path, data in files.items():
        if not data.strip() or b"\x00" in data:
            raise ValueError(f"无效的许可文本 {path}")
        data.decode("utf-8")
    return files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path, help="未创建的输出目录，例如 dist/SAA-Daily/licenses")
    dest = parser.parse_args().destination
    if dest.exists() or dest.is_symlink():
        parser.error("输出目录已存在，请指定新目录")
    files = collect()
    dest.mkdir(parents=True)
    for relative, data in files.items():
        output = dest / relative
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(data)
    print(f"已收集 {len(files) - 1} 份许可和声明，详见 licenses/INDEX.md")


if __name__ == "__main__":
    main()
