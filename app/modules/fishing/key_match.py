"""钓鱼按键的本地文字匹配，不做键鼠操作。"""

from rapidfuzz import process, utils


def match_key(text, choices):
    """保持原界面使用的整数分数，空 OCR 和空候选无匹配。"""
    if not isinstance(text, str) or not utils.default_process(text):
        return None
    keys = [key for key in choices if isinstance(key, str) and utils.default_process(key)]
    result = process.extractOne(text, keys, processor=utils.default_process)
    return (result[0], round(result[1])) if result else None
