"""离线角色立绘。原图单独存放，取景和资源来源见 docs/OPERATIVES.md。"""

import sys
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from typing import NamedTuple

from PyQt5.QtCore import QBuffer, QIODevice, QRect, QRunnable, QSize, QThreadPool
from PyQt5.QtGui import QImage, QImageReader

from app.common.operatives import BY_CODE, OPERATIVES, Operative

_ROOT = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[2]
PORTRAIT_DIR = _ROOT / "portraits"


class Frame(NamedTuple):
    x: int
    y: int
    side: int
    digest: str


# 以画面宽 216 为基准记录眼睛中点及方形边长，避免侧脸和不同姿势被统一居中裁掉。
# 指纹与取景一一对应，误放成同一队员的另一套装甲时不可用它代替。
FRAMES = {
    "[不予显示]": Frame(90, 109, 131, "9d5536ce9fa637c43e1fa13f9338f99c897f6411d0e98e461a76cc0338289952"),
    "辉夜": Frame(90, 114, 133, "44216415e8e0f0ff8a346ad5d2b81a4ef8346ee15e933d0b22ab78f368ae9e53"),
    "时之重奏": Frame(77, 97, 128, "3fadaf9e74d54edc5f9ed99ac1ed11d75c7fafa593d5378faae43f5c82429793"),
    "星期三": Frame(103, 94, 135, "03e5c7d473a829fd4505b4c97f641976501a0679e9ab90c8524c433d1effc976"),
    "狂猎": Frame(100, 112, 134, "30c3149906cdcb53845ce9a2dd58e201e993be4ec8567b6b6056b150809d7713"),
    "无限之视": Frame(103, 90, 127, "16b70c4acf85006155ba54fb13779a6ec99820f45f2f9809d67f99bc7c58b14d"),
    "四手": Frame(94, 110, 123, "471cf309862e1477053660e9c70f5f5d161eb5a7908ae6bd9042448fc9d3a4d7"),
    "悸响": Frame(96, 107, 122, "505f3b6ababd6e0277c737177ef656ddd9cc43733f0bf212471a6134f914502a"),
    "小太阳": Frame(111, 101, 126, "f07a7dd9ed332a9b7504006cdebf8a9108d2c8a21735d0b023618f0dad944ecd"),
    "缄默": Frame(113, 113, 142, "a865919aaca3aa6bb8b2bd8252e4ddf76671fa9d185689bdb1b48763cc710344"),
    "驰掣": Frame(109, 110, 137, "8bbda70182c7e7201f99a550f4129fb73d153ed97efae611ab50a9dd5d20645f"),
    "炬芯": Frame(139, 99, 130, "4b94275565b62664489afdbecf28ccc7dc3ff2ffe0f0a593d7ef17c1f481e6d1"),
    "绷带小姐": Frame(107, 93, 135, "f00acbdada34bd2abefa2f8ff131aa29990da28b5c7ac23b05b8b0af5bacb9cd"),
    "雨燕": Frame(132, 102, 123, "71dd6af6e53f54f1ba1a71a043ad5e5d49454783ca965b7435b00b1538de7e1b"),
    "幽潮": Frame(95, 89, 118, "c429ceb900f5cdf058d971b6e1f8a42dd8c2c6f2778c19401b301b376bfb9490"),
    "霄鹰": Frame(125, 96, 140, "7760b9df11130f48266683a45161a16f61691bafcad503ba0095316d99fca72b"),
    "旧日王牌": Frame(101, 114, 120, "c46e07cf4f20b4e39dee73c6c829d7fbb1e1d316441446aaf433afa6b12f178f"),
    "藏锋": Frame(112, 99, 139, "da4c8ec7298df4d9a5c54d9c6c326800deac27ff494a8a6117c3650e58167248"),
    "霆光": Frame(99, 99, 139, "24a88fd9140a9f90e5085a5e51dc842ac148c55fc938d2b1a5c01cfa2e395cb4"),
    "双面": Frame(108, 114, 216, "4d99e5a6fe01cae846df017d258dd0786841c2a432694d43671b91399e1cdfa8"),
    "悖谬": Frame(93, 95, 128, "b730b491ad05b62efa734adcce16b4566b846af55ed5df7aab656b08a89b0052"),
    "黄金狮子": Frame(75, 109, 122, "4785e5177a7f595ac8ea25345009be5d95ee247508db1664c94507d09dc01cfc"),
    "咎冠": Frame(102, 108, 130, "d7e6a6aeecf2de1bdef33683922f2612e05e73db0c5afe74b417d2978ba34b38"),
    "辉耀": Frame(110, 94, 130, "c1c354bf087ade466e1b4f45fb0880d3bca664942863a50ec8627b96fa1bdb14"),
    "澄意": Frame(136, 101, 146, "fadfa7d0014e1b0f5de74223570ff63a5d6f2cfdeecd95a7a2fcb41192320020"),
    "养生专家": Frame(120, 96, 123, "201000271889eef11633fe7230bf431280d1ddf98994b3ee2bc5b87dd48ec7d8"),
    "冬至": Frame(118, 114, 135, "5bdb9a4ed3d9d95bd006a7bb6af156b8f05e19253acd95574a494c999e09a396"),
    "夜天光": Frame(133, 91, 127, "8a555fc9e043374ddf8436eec94f7d81ce4dd430b88d1bc4f42449f9c5c6bd17"),
    "姐姐大人": Frame(99, 94, 135, "0826b873586e3e71ecf6fd9bd11b97962c565b41b294e35c9a1ab10883ac9560"),
    "羽蜕": Frame(128, 102, 133, "2e3e5786bc328b43c97cca6a1127a2cf06390d07464d6bbcbc4f992bf4f7b12a"),
    "澜风": Frame(104, 93, 133, "7c915c6fe53b8316c9a2788f7054f99429161614557388c849e9470de3bd9945"),
    "猫猫": Frame(92, 96, 120, "9f8b8135d07d37159479e99bb41381188fdc1aa4568d86724db10bf5756852fc"),
    "溯影": Frame(88, 108, 120, "181c6a54429f3e1bc0d232f6d872cc1c406f57e6662afea4af202c7f1905fe0f"),
    "莲驱": Frame(91, 111, 135, "bc2fa835b87d7f71e70049d19ec20923cc1692aef4c457b3dab45cef907c0de7"),
    "小金鱼": Frame(91, 107, 132, "8df49de32623d3f3b731d36f8030c0398cc0c80bad830b9f8030f9b158da1dc7"),
    "瞬刻": Frame(97, 105, 134, "b8ea1063125b48bf5688550146b21af056722f7bcfb52b08376013667df3cbe0"),
    "悠游": Frame(103, 115, 145, "9d19934385e265df8bff3f63a0c366285c19faef0e853bfa9a165a660689de12"),
    "观测者": Frame(96, 93, 135, "17afc84d525c26c367958b8919abac1092f2cede26d2a4508e83cf3d94e5b7f7"),
    "云篆": Frame(114, 107, 128, "c00cdaee8f797c2afae7d66d57dc72d1e0560a65d3616659f43307e88acf8121"),
    "琼弦": Frame(98, 101, 128, "2b6562d2fdc1cb97ad5e7d2914fd0bf8d95d3251933ba8ebb9c935a0e066b636"),
    "蓝闪": Frame(103, 100, 136, "16fe2978c9546d6204b90dee378cd019f0d37f61f093e3cae677f3eb05cd6e44"),
    "朝翼": Frame(108, 94, 137, "5fe77285f4c11f37d65e4fc0da264a768caf3fd0ecf4b8c019098018a6f54ffe"),
    "狂诗": Frame(110, 108, 139, "e1a7761e9d1c7c5c57d5250a5e8b87d7057a8361d58839f64efadc2f59784658"),
    "豹豹": Frame(88, 105, 142, "95daeb20466465c63ab2a9aebaf5e76181a1bd8b75ffcf9306fc2c88c42b2829"),
    "魔术师": Frame(96, 97, 138, "2f4f0ff42a462c66b300b5f64961fda1797c1247d62ca68807e96c488c48bd43"),
    "绮幻": Frame(102, 103, 137, "1922a09e71a611aee156f4ff76ee69aca5a0b84b8bdfe4526eb5c204fa3d9485"),
    "龙舌兰": Frame(110, 103, 141, "a7a1dc62bdb55351614318cce1d13f65be86a3f2c042c1d83e43b9338516ef71"),
    "天鹅座": Frame(94, 101, 140, "a288469f03dc6be6b61b146ed2494baacad12859f49a40fb4cd63d788698e0fb"),
    "小天师": Frame(128, 94, 131, "b0e53782247d5cfa4ebd2510ff6f731e2c77d04e898cb96f4c2bac7c99cef45c"),
    "灵鉴": Frame(113, 102, 140, "b494d38c83ffc66474692fbb84023d4062a56352370817439215520e654f3057"),
    "冥河代理人": Frame(97, 95, 139, "d9178eae83e623c506959284abdee9434409e1621e01d5c75a523f8edfc76100"),
    "绯月": Frame(106, 124, 146, "1a2f7c7534fb0e7a96d07a2cef1d5d96bb308e8ac1f047f19f8843d3bf9fc877"),
    "星彩": Frame(105, 108, 141, "069bf70a1805978db14b713b25cd59a70f5bd6d80222fb2a7ccbda9ea280f1c4"),
    "瑞狐": Frame(102, 113, 137, "baa14439849811355c58592a1651fed89df19537fcabdfe90e2933314469f0b6"),
}


@lru_cache(maxsize=64)
def portrait_image(item: Operative) -> QImage | None:
    """按需解码并只缓存头像大小的画面。返回值只读，可跨线程绘制。"""
    frame = FRAMES.get(item.code)
    if frame is None or BY_CODE.get(item.code) != item:
        return None
    try:
        with (PORTRAIT_DIR / f"{item.code}.png").open("rb") as stream:
            data = stream.read(2 * 1024 * 1024 + 1)
    except OSError:
        return None
    if sha256(data).hexdigest() != frame.digest:
        return None

    # 解码校验过的同一份内容，无需保留大幅原图或在磁盘写入头像缓存。
    buffer = QBuffer()
    buffer.setData(data)
    buffer.open(QIODevice.ReadOnly)
    reader = QImageReader(buffer, b"png")
    size = reader.size()
    if size not in (QSize(450, 800), QSize(1080, 1920), QSize(201, 201)):
        return None
    scale = size.width() / 216
    side = round(frame.side * scale)
    area = QRect(round(frame.x * scale - side / 2), round(frame.y * scale - .53 * side), side, side)
    if not QRect(0, 0, size.width(), size.height()).contains(area):
        return None
    reader.setClipRect(area)
    reader.setScaledSize(QSize(240, 240))
    image = reader.read()
    return image if image.size() == QSize(240, 240) else None


class _WarmPortraits(QRunnable):
    def run(self):
        # 工作线程仅处理 QImage，无窗口、配置、游戏输入或网络操作。
        for item in OPERATIVES:
            portrait_image(item)


def warm_portraits():
    if PORTRAIT_DIR.is_dir():
        QThreadPool.globalInstance().start(_WarmPortraits())


def check_portraits() -> bool:
    """不带图包时使用内置绘制。若安装了图包，自检验证所有装甲。"""
    return not PORTRAIT_DIR.exists() or all(portrait_image(item) is not None for item in OPERATIVES)
