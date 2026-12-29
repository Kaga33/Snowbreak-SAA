# 读取 OCR 替换配置
import json

from app.common.logger import logger
from app.common.setting import CONFIG_FOLDER
from app.modules.ocr.ocr import OCR

with open(CONFIG_FOLDER / "ocr_replacements.json", 'r', encoding='utf-8') as file:
    replacements = json.load(file)

# 初始化 OCR 对象
ocr = OCR(logger, replacements)
