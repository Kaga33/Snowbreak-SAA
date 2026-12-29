import os
import re
from pathlib import Path

import cpufeature
import cv2
import numpy as np
import win32api
import win32con
import win32gui

from app.common.config import config
from app.common.window_status import game_window_title, get_hwnd


def random_normal_distribution_int(a, b, n=15):
    """
    在区间 [a, b) 内产生符合正态分布的随机数，原理是取n个随机数的平均值来模拟正态分布
    :param a: 最小值
    :param b: 最大值
    :param n: 随机数的数量，值越大分布越集中
    :return:int
    """
    if a < b:
        output = np.mean(np.random.randint(a, b, size=n))
        return int(output.round())
    else:
        return b


def random_rectangle_point(area, n=3):
    """
    在区域内产生符合二维正态分布的随机点，通常在点击操作中使用
    :param area: ((upper_left_x, upper_left_y), (bottom_right_x, bottom_right_y)).
    :param n: 随机数的数量，值越大分布越集中
    :return: tuple(int): (x, y)
    """
    # print(f"{area=}")
    # area=((1285, 873), (1417, 921))
    x = random_normal_distribution_int(area[0][0], area[1][0], n=n)
    y = random_normal_distribution_int(area[0][1], area[1][1], n=n)
    return x, y


def is_fullscreen(hwnd):
    """
    判断窗口是否全屏运行
    :param hwnd: 窗口句柄
    :return: True if the window is fullscreen, False otherwise
    """
    # 获取窗口的矩形区域（left, top, right, bottom）
    window_rect = win32gui.GetWindowRect(hwnd)
    window_width = window_rect[2] - window_rect[0]  # 窗口宽度
    window_height = window_rect[3] - window_rect[1]  # 窗口高度

    # 获取屏幕的宽度和高度
    screen_width = win32api.GetSystemMetrics(win32con.SM_CXSCREEN)
    screen_height = win32api.GetSystemMetrics(win32con.SM_CYSCREEN)

    # 判断窗口大小是否与屏幕大小一致
    if window_width == screen_width and window_height == screen_height:
        return True
    else:
        return False


def get_all_children(widget):
    """
    递归地获取指定QWidget及其所有后代控件的列表。

    :param widget: QWidget对象，从该对象开始递归查找子控件。
    :return: 包含所有子控件（包括后代）的列表。
    """
    children = []
    for child in widget.children():
        children.append(child)
        children.extend(get_all_children(child))  # 递归调用以获取后代控件
    return children


# 添加随机噪声的函数
def add_noise(image, noise_factor=0.01):
    noise = np.random.normal(0, 1, image.shape) * noise_factor
    noisy_image = np.clip(image + noise, 0, 255).astype(np.uint8)
    return noisy_image


def cpu_support_avx2():
    """
    判断 CPU 是否支持 AVX2 指令集。
    """
    config.set(config.cpu_support_avx2, cpufeature.CPUFeature["AVX2"], save=False)
    return cpufeature.CPUFeature["AVX2"]


def count_color_blocks(image, lower_color, upper_color, preview=False):
    """计算颜色块数量，并可选择预览掩膜"""
    hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, lower_color, upper_color)

    if preview:  # 添加预览模式
        # 将掩膜与原图叠加显示
        masked_img = cv2.bitwise_and(image, image, mask=mask)
        cv2.imshow("Mask Preview", masked_img)
        # cv2.waitKey(1)  # 保持1ms后自动关闭（非阻塞模式）
        cv2.waitKey(0)  # 按任意键继续（阻塞模式）

    contours, _ = cv2.findContours(mask, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    return len(contours)


def rgb_to_opencv_hsv(r, g, b):
    # 输入：RGB 值（范围 0-255）
    # 输出：OpenCV 格式的 HSV 值（H:0-179, S:0-255, V:0-255）
    rgb_color = np.uint8([[[b, g, r]]])  # OpenCV 使用 BGR 顺序
    hsv_color = cv2.cvtColor(rgb_color, cv2.COLOR_BGR2HSV)
    return hsv_color[0][0]


def get_hsv(target_rgb):
    # 转换为 OpenCV 的 HSV 值
    h, s, v = rgb_to_opencv_hsv(*target_rgb)

    # 设置容差范围
    h_tolerance = 2
    s_tolerance = 35
    v_tolerance = 10

    lower_color = np.array([max(0, h - h_tolerance), max(0, s - s_tolerance), max(0, v - v_tolerance)])
    upper_color = np.array([min(179, h + h_tolerance), min(255, s + s_tolerance), min(255, v + v_tolerance)])

    print(f"Lower HSV: {lower_color}")
    print(f"Upper HSV: {upper_color}")


def get_start_arguments(start_path, start_model, exe_path: str = None):
    """
    自动判断是什么服，什么启动器，返回对应的启动参数
    :param start_path: 启动路径，由用户提供，可以在启动器查看
    :param start_model: 由用户设置，在SAA设置中选服
    :return:
    """
    start_path = os.path.normpath(start_path)

    # 如果传了 exe_path，就用它推 userdir；否则退回老逻辑
    if exe_path and os.path.exists(exe_path):
        user_dir = resolve_userdir(start_path, exe_path)
    else:
        user_dir = os.path.join(start_path, 'game').replace('\\', '/')

    arg = None

    # 国服
    if start_model == 0:
        if has_folder_in_path(start_path, "Temp"):
            arg = [
                "-FeatureLevelES31",
                "-ChannelID=jinshan",
                f"-userdir={user_dir}",
                '--launcher-language="en"',
                '--launcher-channel="CBJQos"',
                '--launcher-gamecode="cbjq"',
            ]
        else:
            arg = [
                "-FeatureLevelES31",
                "-ChannelID=jinshan",
                f"-userdir={user_dir}",
            ]

    # b服
    elif start_model == 1:
        arg = [
            "-FeatureLevelES31",
            "-ChannelID=bilibili",
            f"-userdir={user_dir}",
        ]

    # 国际服（Steam/Epic）
    elif start_model == 2:
        arg = [
            "-FeatureLevelES31",
            "-channelid=seasun",
            "steamapps",
        ]

    return arg


def resolve_game_exe(start_path: str) -> str:
    start_path = os.path.normpath(start_path)

    candidates = [
        os.path.join(start_path, r"game\Game\Binaries\Win64\Game.exe"),
        os.path.join(start_path, r"Game\Binaries\Win64\Game.exe"),
        # 容错：用户选到子目录
        os.path.join(start_path, r"..\game\Game\Binaries\Win64\Game.exe"),
        os.path.join(start_path, r"..\Game\Binaries\Win64\Game.exe"),
    ]

    for p in candidates:
        p = os.path.normpath(p)
        if os.path.exists(p):
            return p

    # 兜底：递归找 Game.exe 且包含 Binaries\Win64
    for root, _, files in os.walk(start_path):
        if "Game.exe" in files:
            p = os.path.normpath(os.path.join(root, "Game.exe"))
            if re.search(r"binaries\\win64", p.lower()):
                return p

    return ""


def resolve_userdir(start_path: str, exe_path: str) -> str:
    """
    目标：userdir（通常是 <root>/game）
    """
    start_path = os.path.normpath(start_path)
    exe_path = os.path.normpath(exe_path)

    # 从 exe 推 root：.../Game/Binaries/Win64/Game.exe -> 往上 3 层到 .../Game
    game_folder = os.path.normpath(os.path.join(os.path.dirname(exe_path), r"..\..\.."))
    # 再往上一层通常是安装根目录（例如 SNOWBREAK）
    root = os.path.normpath(os.path.join(game_folder, r".."))

    # 兼容原来的设计：优先 <root>/game
    cand1 = os.path.join(root, "game")
    if os.path.isdir(cand1):
        return cand1.replace("\\", "/")

    # 有些结构可能直接就是 root 本身作为 userdir（或 game_folder）
    if os.path.isdir(start_path) and os.path.isdir(os.path.join(start_path, "Game")):
        # 用户很可能选的是 root
        return start_path.replace("\\", "/")

    return root.replace("\\", "/")


def has_folder_in_path(path, dir_name):
    """
    判断指定路径是否包含名为 dir_name 的文件夹（区分大小写）
    :param path: 要检查的路径
    :param dir_name: 要检查的文件夹名字
    :return: bool: 如果包含 dir_name 文件夹返回 True，否则返回 False
    """
    try:
        path = Path(path)
        for item in path.iterdir():
            if item.is_dir() and item.name == dir_name:
                return True
        return False
    except Exception as e:
        print(f"检查子文件夹出错:{e}")
        return False


def is_exist_snowbreak():
    title = game_window_title(config.server_interface.value)
    return get_hwnd(title, "UnrealWindow") if title else None


def get_local_version(file_path="update_data.txt"):
    """
        从txt文件中读取第二行的版本信息

        参数:
            file_path (str): txt文件路径

        返回:
            str: 版本信息字符串
        """
    try:
        with open(file_path, 'r', encoding='utf-8') as file:
            # 读取所有行
            lines = file.readlines()
            # 检查是否有至少两行
            if len(lines) >= 2:
                # 返回第二行并去除前后空白字符
                return lines[1].strip()
            else:
                print("文件行数不足，没有版本信息")
                return None
    except FileNotFoundError:
        print(f"{file_path}文件未找到")
        return None
    except Exception as e:
        print(f"读取文件时出错: {str(e)}")
        return None
