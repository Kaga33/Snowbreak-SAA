"""页标题判定只读 OCR 结果，不需要真实截图或窗口。"""
import unittest

from app.modules.get_reward.task_page import TITLE_RECT, TaskPage, read_heading


def word(text, x=1034, y=263, width=52, height=25, score=.98, scale=1):
    left = (x - width / 2 - TITLE_RECT[0]) * scale
    top = (y - height / 2 - TITLE_RECT[1]) * scale
    return [text, score, [[left, top], [left + width * scale, top + height * scale]]]


class TaskTitleTests(unittest.TestCase):
    def test_whole_titles_and_scaled_local_boxes(self):
        for title, result in ((" 日 常 任 务 ", TaskPage.DAILY), ("每曰", TaskPage.DAILY),
                              ("定期任务", TaskPage.PERIODIC), ("每周", TaskPage.PERIODIC),
                              ("周常", TaskPage.PERIODIC)):
            for scale in (2 / 3, 1, 2):
                with self.subTest(title=title, scale=scale):
                    words = [word(title, 1070, 268, width=106, scale=scale)]
                    self.assertIs(read_heading(words, 1 / scale, 1 / scale), result)

    def test_only_adjacent_same_line_boxes_can_form_a_heading(self):
        self.assertIs(read_heading([word("任务", 1066), word("日常", 1008)], 1, 1), TaskPage.DAILY)
        self.assertIs(read_heading([word("每", 1011, width=22), word("周", 1037, width=22)], 1, 1),
                      TaskPage.PERIODIC)
        for second in (word("任务", 1066, 292), word("任务", 1120), word("已完成", 1066),
                       word("任务", 1066, score=.6), word("任务", 1010)):
            self.assertIs(read_heading([word("日常", 1008), second], 1, 1), TaskPage.UNKNOWN)

    def test_ambiguous_truncated_or_misplaced_names_never_authorize_a_claim(self):
        for label in ("常", "定", "日常任", "每周任", "日常作", "任务", "剩余日常", "日常奖励"):
            self.assertIs(read_heading([word(label)], 1, 1), TaskPage.UNKNOWN)
        for row in (word("定期", 908), word("日常", 1165), word("日常", y=217),
                    word("周常", y=311), word("日常", 1035, width=358),
                    word("日常", y=235, height=74), word("定期", y=290, height=76)):
            self.assertIs(read_heading([row], 1, 1), TaskPage.UNKNOWN)
        self.assertIs(read_heading([word("日常"), word("定期")], 1, 1), TaskPage.CONFLICT)

    def test_activity_and_pass_take_precedence_even_when_split_or_in_another_box(self):
        for words in ([word("日常活动")], [word("日常"), word("凭 证", y=215)],
                      [word("日常", 1010), word("活", 1052, width=20), word("动", 1075, width=20)]):
            self.assertIs(read_heading(words, 1, 1), TaskPage.BLOCKED)

    def test_invalid_input_is_rejected(self):
        for words in (None, [], [None], [["日常", .98]], [word(None)], [word("定期", width=0)],
                      [word("日常", x=float("inf"))], [word("日常", y=float("nan"))],
                      [word("日常", score="1")], [word("日常", score=True)],
                      [word("日常", score=1.2)], [word("日常", score=.79999)]):
            with self.subTest(words=words):
                self.assertIs(read_heading(words, 1, 1), TaskPage.UNKNOWN)
