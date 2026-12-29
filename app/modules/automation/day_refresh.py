"""只识别游戏的跨日数据刷新提示。等待主页恢复时不再次确认。"""

from dataclasses import dataclass, field

from app.common.confirmation import ConfirmationInterrupted, raw_ocr, unique_button
from app.common.screen_labels import crop
from app.modules.get_reward.task_receipt import TaskReceipt

MESSAGE = crop((505, 373, 1415, 514))
CONFIRM = crop((936, 726, 1048, 804))
NOTICE = "检测到时间节点变化需要更新数据"


def _message(lines):
    """允许分成两段及中英文逗号，不接受缺字、额外文字或低置信度。"""
    text = ""
    confident = True
    for row in lines or ():
        if not isinstance(row, (list, tuple)) or len(row) != 3 or not isinstance(row[0], str):
            return "", False
        text += "".join(row[0].split()).replace("，", "").replace(",", "")
        confident &= type(row[1]) in (int, float) and .9 <= row[1] <= 1
    return text, confident


@dataclass
class DayRefresh:
    pending: bool = False
    sent: bool = False
    first_input: int | None = None
    ready: bool = False
    receipt: TaskReceipt = field(default_factory=TaskReceipt)

    @raw_ocr()
    def update(self, auto, deadline):
        """返回 True 时本帧不再进行其他回退操作。"""
        if self.sent:
            # 只处理刚确认跨日后出现的奖励回执，等待时不再按返回键。
            self.receipt.update(auto, deadline)
            return True
        text, confident = _message(auto.read_text_from_crop(crop=MESSAGE, is_log=False))
        if "时间节点变化" in text or "需要更新数据" in text:
            self.pending = True
        if not self.pending:
            return False
        stamp = getattr(auto, "_input_at_capture", None)
        if stamp is None or (self.first_input is not None and self.first_input != stamp):
            raise ConfirmationInterrupted("跨日刷新期间输入状态变化")
        self.first_input = stamp
        if text != NOTICE or not confident:
            self.ready = False
            return True
        lines = auto.read_text_from_crop(crop=CONFIRM, is_log=False)
        if not unique_button(lines, "确定"):
            self.ready = False
            return True
        if not self.ready:
            self.ready = True
            return True
        if not auto.click_element("确定", "text", crop=CONFIRM, include=False, need_ocr=False,
                                  action="verified_click", deadline=deadline):
            raise ConfirmationInterrupted("跨日刷新按钮已失效")
        self.sent = True
        auto.logger.info("已确认跨日数据刷新，等待游戏主页")
        return True
