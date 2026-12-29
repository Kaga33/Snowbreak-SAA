# 许可、署名与对应源码

SAA 日常维护版由社区独立维护，基于 LaoZhuJackson 和[上游贡献者](https://github.com/LaoZhuJackson/SnowbreakAutoAssistant/graphs/contributors)的 [SnowbreakAutoAssistant](https://github.com/LaoZhuJackson/SnowbreakAutoAssistant/tree/2b4517c1ca9db3011ef284e7175431799258eba7)。助手代码按 [GNU GPL 第 3 版](LICENSE) 提供，修改记录和构建步骤见 [README](README.md)。本项目没有接收原仓库的管理权，也不代表游戏方。

## 查找源码和许可

在[发布页](https://github.com/Kaga33/Snowbreak-SAA/releases)选取与程序相同的版本，下载对应源码。源码中包括 `SAA-Daily.spec`、`requirements-daily.lock` 和构建所用的许可收集脚本。便携包在 `licenses/INDEX.md` 中列出锁定的依赖、版本、发布文件和随附声明。源码仓库的 [licenses](licenses/) 目录只预存需要单独补充的原文。

各组件保留各自的版权和许可。可从下表或随包索引获取指定版本的第三方源码。PyPI 页面的 **Source Distribution** 栏提供源码压缩包。如果对应源码不可用，请在[本项目问题页](https://github.com/Kaga33/Snowbreak-SAA/issues)注明版本和缺失的组件。

| 组件 | 来源与使用方式 |
| --- | --- |
| Qt 5.15.2 | 动态加载 Qt 库，随包提供 GPLv3 和 LGPLv3 文本。见 [Qt 对应源码](https://download.qt.io/archive/qt/5.15/5.15.2/single/) 和 [Qt 5.15 第三方声明](https://doc.qt.io/archives/qt-5.15/licenses-used-in-qt.html)。 |
| PyQt 及界面库 | 使用 [PyQt5 5.15.13](https://pypi.org/project/PyQt5/5.15.13/#files)、[PyQt-Fluent-Widgets 1.11.3](https://pypi.org/project/PyQt-Fluent-Widgets/1.11.3/#files) 与 [PyQt5-Frameless-Window 0.8.2](https://pypi.org/project/PyQt5-Frameless-Window/0.8.2/#files) 的 GPLv3 版本。 |
| 图像识别 | 上游助手适配了 [OnnxOCR](https://github.com/jingsongliujing/OnnxOCR/tree/0eb754ac6b378ab334a4f0b96f5a5ae4859b9993) 和 [PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR)。PP-OCRv5 的检测、方向分类、识别模型和字典与[这份模型目录](https://github.com/jingsongliujing/OnnxOCR/tree/0eb754ac6b378ab334a4f0b96f5a5ae4859b9993/onnxocr/models/ppocrv5)一致，保留 PaddlePaddle Authors 的声明及 [Apache 2.0 许可](licenses/OnnxOCR/LICENSE)。 |
| 推理和图像处理 | 便携版使用 [ONNX Runtime 1.19.0 CPU 版](https://github.com/microsoft/onnxruntime/tree/v1.19.0) 和 [OpenCV Python 4.11.0.86](https://pypi.org/project/opencv-python/4.11.0.86/#files)。随包保留 `ThirdPartyNotices.txt` 和 `LICENSE-3RD-PARTY.txt`，其中还列出了其他平台和可选组件。 |
| 几何运算 | [Shapely 2.1.2](https://pypi.org/project/shapely/2.1.2/#files) 通过动态库调用 [GEOS 3.13.1](https://github.com/libgeos/geos/tree/3.13.1)。GEOS 的 LGPL 2.1 文本见随包 `LICENSE_GEOS`。 |
| 桌面和窗口 | [MouseInfo 0.1.3](https://pypi.org/project/MouseInfo/0.1.3/#files)、[PyGetWindow 0.0.9](https://pypi.org/project/PyGetWindow/0.0.9/#files) 及 [PyWinRT 3.2.1](https://github.com/pywinrt/pywinrt/tree/v3.2.1) 分别补入 [GPLv3 原文](licenses/MouseInfo/LICENSE.txt)、[BSD 声明](licenses/PyGetWindow/LICENSE.txt)和 [MIT 声明](licenses/pywinrt/LICENSE)。 |
| 运行时和构建 | 使用 [CPython 3.10.20](https://github.com/python/cpython/tree/v3.10.20) 的 [python-build-standalone 构建](https://github.com/astral-sh/python-build-standalone/tree/20260408)。[附带库声明](licenses/python-build-standalone/)覆盖 OpenSSL 1.1、Tcl、libffi 等组件。打包工具见 [PyInstaller 许可和例外](https://pyinstaller.org/en/stable/license.html)。 |

## 修改和替换动态库

可修改、重新构建并替换符合接口要求的 Qt 和 GEOS 库，也可为调试这些修改进行相应的逆向工程。先在单独目录解压程序并退出该副本，保留相同架构、文件名和目录结构，将新版库放到 `PyQt5/Qt5/bin` 或 `Shapely.libs`。Qt 插件也要与所用 Qt 版本兼容。然后运行 `SAA-Daily.exe --self-check`。如果接口有变化，可按 [README](README.md) 从源码重新构建。

## 游戏素材与使用范围

游戏名称、角色与上游识别模板涉及的图像权利归相应权利人。助手的 GPL 许可不授予游戏素材的额外权利或游戏自动化许可。公开包不包含本地角色立绘。使用前请阅读[西山居游戏使用协议](https://help.xoyo.com/agreement?name=kingsoft-network-game-agreement)或所在渠道的相应条款。
