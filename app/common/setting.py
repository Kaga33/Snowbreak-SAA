# coding: utf-8
from pathlib import Path

# change DEBUG to False if you want to compile the code to exe
DEBUG = "__compiled__" not in globals()

YEAR = 2025
AUTHOR = "LaoZhu"

APP_NAME = "SnowbreakAutoAssistant"
REPO_URL = "https://github.com/Kaga33/Snowbreak-SAA"
RELEASES_URL = REPO_URL + "/releases/latest"
ISSUES_URL = REPO_URL + "/issues"
UPSTREAM_URL = "https://github.com/LaoZhuJackson/SnowbreakAutoAssistant"
AGREEMENT_URL = "https://help.xoyo.com/agreement?name=kingsoft-network-game-agreement"

CONFIG_FOLDER = Path('AppData').absolute()
CONFIG_FILE = CONFIG_FOLDER / "config.json"
