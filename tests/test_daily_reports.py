"""最近一轮报告的耗时、终态和本地落盘。"""
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app.common.daily_report import RunReport, format_duration


class ReportTests(unittest.TestCase):
    names = ("领取物资", "商店购买", "任务奖励")

    def test_precheck_and_execution_keep_original_order_and_separate_timing(self):
        with patch("app.common.daily_report.time.monotonic", side_effect=[5, 20, 24.5, 25, 26.125, 27]):
            run = RunReport(self.names)
            run.record("商店购买", "已跳过", "预算为 0")
            run.begin("领取物资")
            run.record("领取物资", "已完成", "检查了好友体力")
            run.begin("任务奖励")
            run.record("任务奖励", "未完成")
            run.finish("failed")
        self.assertEqual(run.ms, 22_000)
        self.assertEqual([r.name for r in run.rows], list(self.names))
        self.assertEqual([r.ms for r in run.rows], [4500, 0, 1125])
        self.assertEqual([r.duration for r in run.rows], ["4 秒", "—", "1 秒"])
        self.assertIn("领取物资  已完成  4 秒", run.as_text())
        self.assertIn("1 项已跳过", run.summary)
        self.assertIn("预算为 0", run.as_text())
        self.assertIn("运行日志", run.rows[-1].detail)
        self.assertEqual(format_duration(35), "< 1 秒")
        self.assertEqual(format_duration(61_425), "1 分 01 秒")

    def test_cancel_keeps_prior_results_and_distinguishes_not_started(self):
        run = RunReport(self.names)
        run.begin("领取物资")
        run.record("领取物资", "已完成")
        run.begin("商店购买")
        run.finish("stopped")
        self.assertEqual([r.state for r in run.rows], ["已完成", "已停止", "未执行"])
        self.assertIn("用户停止", run.rows[2].detail)
        run.finish("end")
        self.assertEqual(run.outcome, "stopped")

    def test_late_cancel_preserves_completed_items(self):
        run = RunReport(["任务奖励"], True)
        run.begin("任务奖励")
        run.record("任务奖励", "已完成")
        run.finish("end")
        run.finish("stopped")
        self.assertEqual(run.rows[0].state, "已完成")
        self.assertIn("取消了结束后的操作", run.as_text())

    def test_recent_record_is_replaced_atomically_and_reopens_without_other_data(self):
        with TemporaryDirectory() as tmp:
            target = Path(tmp) / "log/daily/latest.json"
            self.assertIsNone(RunReport.load(self.names, target))
            run = RunReport(self.names)
            run.finish("no_auto")
            run.save(target)
            old_bytes = target.read_bytes()
            another = RunReport(["领取物资", "任务奖励"], True)
            another.finish("stopped")
            with patch.object(Path, "replace", side_effect=PermissionError), self.assertRaises(PermissionError):
                another.save(target)
            self.assertEqual(target.read_bytes(), old_bytes)
            self.assertEqual(list(target.parent.iterdir()), [target])
            another.save(target)
            reopened = RunReport.load(self.names, target)
            self.assertEqual(reopened.as_text(), another.as_text())
            self.assertEqual(reopened.mode, "纯领取")
            data = json.loads(target.read_bytes())
            self.assertEqual(set(data), {"version", "collect_only", "ms", "rows", "started", "outcome", "reason"})
            self.assertEqual(set(data["rows"][0]), {"name", "state", "detail", "ms"})

    def test_old_logistics_name_is_readable_but_cannot_duplicate_the_new_task(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "daily.json"
            names = ("体力消耗", "任务奖励")
            run = RunReport(["常规后勤", "任务奖励"])
            run.finish("stopped")
            run.save(path)
            self.assertEqual(RunReport.load(names, path).as_text(), run.as_text())
            run.rows[1].name = "体力消耗"
            run.save(path)
            self.assertIsNone(RunReport.load(names, path))

    def test_corrupt_or_foreign_reports_are_ignored(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "daily.json"
            run = RunReport(self.names)
            run.finish("failed", "等待游戏窗口超时")
            run.save(path)
            saved = json.loads(path.read_text("utf-8"))
            bad = saved["rows"][0]
            for wrong in [None, [], {}, False, {**saved, "ms": True}, {**saved, "collect_only": 1},
                          {**saved, "outcome": []}, {**saved, "started": "now"},
                          {**saved, "rows": [bad, bad]}, {**saved, "rows": [{**bad, "name": "活动"}]},
                          {**saved, "rows": [{**bad, "detail": "a\nb"}]},
                          {**saved, "rows": [{**bad, "state": "执行中"}]},
                          {**saved, "rows": [{**bad, "ms": -1}]}]:
                with self.subTest(wrong=wrong):
                    path.write_text(json.dumps(wrong), "utf-8")
                    self.assertIsNone(RunReport.load(self.names, path))
            for bad_bytes in (b"[", b"not-json", b"\xff", b"x" * 40_000):
                path.write_bytes(bad_bytes)
                self.assertIsNone(RunReport.load(self.names, path))
