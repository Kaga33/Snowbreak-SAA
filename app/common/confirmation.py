"""核对交易与免费资格时，使用原始文字和同一幅画面中的按钮。"""
from contextlib import contextmanager
from contextvars import ContextVar

raw_text_required = ContextVar("raw_text_required", default=False)


class ConfirmationInterrupted(RuntimeError):
    """取图后发现用户操作。当前确认失效，不再发送输入。"""


def unique_button(lines, name):
    return (isinstance(lines, (list, tuple)) and len(lines) == 1
            and isinstance(lines[0], (list, tuple)) and len(lines[0]) == 3
            and lines[0][0] == name and type(lines[0][1]) in (int, float)
            and .9 <= lines[0][1] <= 1)


@contextmanager
def raw_ocr():
    # 后台可能同时有其他识别任务，不能临时改写共享 OCR 实例或全局替换表。
    token = raw_text_required.set(True)
    try:
        yield
    finally:
        raw_text_required.reset(token)
