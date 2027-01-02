"""最后一轮日常的结构化记录。只收固定的任务名和模块摘要，不摘取日志、截图或异常原文。"""
import json
import time
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

REPORT_PATH = Path("log/daily/latest.json")
OUTCOMES = {
    "end": "流程结束",
    "skipped": "全部跳过",
    "failed": "未全部完成",
    "no_auto": "未连接游戏",
    "stopped": "已停止",
}
FINISHED = ("已完成", "已跳过", "未完成", "已停止", "未执行")
FALLBACK = {
    "已完成": "流程已完成",
    "已跳过": "当前条件不满足",
    "未完成": "未确认执行结果，请查看运行日志",
    "已停止": "用户停止了本轮任务",
    "未执行": "前序任务中断",
}
TIME_FORMAT = "%Y-%m-%d %H:%M:%S"


def format_duration(ms):
    if ms < 1000:
        return "< 1 秒"
    seconds = ms // 1000
    if seconds < 60:
        return f"{seconds} 秒"
    minutes, rest = divmod(seconds, 60)
    return f"{minutes} 分 {rest:02d} 秒"


def _elapsed(start):
    return max(0, round((time.monotonic() - start) * 1000))


@dataclass
class TaskResult:
    name: str
    state: str = "等待执行"
    detail: str = ""
    ms: int = 0

    @property
    def duration(self):
        return "—" if not self.ms and self.state in ("已跳过", "未执行") else format_duration(self.ms)


class RunReport:
    """预检和启动等待与运行共用一份顺序清单。线程结束后才交给界面。"""

    def __init__(self, names=(), collect_only=False):
        self.started = datetime.now().strftime(TIME_FORMAT)
        self.collect_only = collect_only
        self.rows = [TaskResult(name) for name in names]
        self.ms = 0
        self.outcome = ""
        self.reason = ""
        self._start = time.monotonic()
        self._task_start = self._start

    @property
    def mode(self):
        return "纯领取" if self.collect_only else "自定义"

    @property
    def summary(self):
        counts = [(state, sum(row.state == state for row in self.rows)) for state in FINISHED]
        return "   ·   ".join(f"{num} 项{state}" for state, num in counts if num)

    def _row(self, name):
        for row in self.rows:
            if row.name == name:
                return row
        row = TaskResult(name)
        self.rows.append(row)
        return row

    def begin(self, name):
        self._row(name).state = "执行中"
        self._task_start = time.monotonic()

    def record(self, name, state, detail=""):
        row = self._row(name)
        if row.state == "执行中":
            row.ms = max(1, _elapsed(self._task_start))
        row.state = state
        note = detail.strip() if isinstance(detail, str) else ""
        if state == "已跳过":
            note = note.removesuffix("，已跳过").removesuffix(f"，已跳过{name}")
        row.detail = note[:160] or FALLBACK[state]

    def finish(self, outcome, reason=""):
        if self.outcome:
            # 用户可能在工作线程收尾到 Qt 分发 finished 之间请求停止。
            if outcome == "stopped" and self.outcome != "stopped":
                self.outcome = outcome
                self.reason = "已停止，取消了结束后的操作"
            return
        self.ms = _elapsed(self._start)
        self.outcome = outcome
        self.reason = reason or {
            "no_auto": "请确认游戏已打开、窗口为 16:9 且渠道正确",
            "stopped": "用户停止了本轮任务",
        }.get(outcome, "")
        for row in self.rows:
            if row.state == "执行中":
                self.record(row.name, "已停止" if outcome == "stopped" else "未完成", self.reason)
            elif row.state == "等待执行":
                self.record(row.name, "未执行", self.reason)

    def as_text(self):
        lines = [f"{self.started}  {self.mode}  {OUTCOMES[self.outcome]}  {format_duration(self.ms)}",
                 self.summary]
        if self.reason:
            lines.append(self.reason)
        lines.extend(f"{r.name}  {r.state}  {r.duration}  {r.detail}" for r in self.rows)
        return "\n".join(lines)

    def save(self, path=REPORT_PATH):
        path = Path(path)
        data = {"version": 1, "started": self.started, "collect_only": self.collect_only,
                "ms": self.ms, "outcome": self.outcome, "reason": self.reason,
                "rows": [asdict(row) for row in self.rows]}
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = None
        try:
            with NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf-8") as stream:
                tmp = Path(stream.name)
                json.dump(data, stream, ensure_ascii=False, indent=2)
            tmp.replace(path)
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)

    @classmethod
    def load(cls, names, path=REPORT_PATH):
        """损坏或过期记录不影响界面启动，也不能改变任务或设置。"""
        def text(value):
            return (isinstance(value, str) and len(value) <= 160
                    and all(ch.isprintable() for ch in value))

        def duration(value):
            return type(value) is int and 0 <= value < 2**53

        try:
            with Path(path).open("rb") as stream:
                data = json.loads(stream.read(32_768))
            if (data["version"] != 1 or type(data["collect_only"]) is not bool
                    or data["outcome"] not in OUTCOMES or not duration(data["ms"])
                    or not text(data["reason"]) or not isinstance(data["rows"], list)
                    or not 1 <= len(data["rows"]) <= len(names)):
                return None
            datetime.strptime(data["started"], TIME_FORMAT)
            result = cls(collect_only=data["collect_only"])
            result.started = data["started"]
            result.ms = data["ms"]
            result.reason = data["reason"]
            result.outcome = data["outcome"]
            seen = set()
            for raw in data["rows"]:
                row = TaskResult(**raw)
                # 保留旧报告的原任务名，新旧名称不能在同一轮重复出现。
                key = "体力消耗" if row.name == "常规后勤" and "体力消耗" in names else row.name
                if (key not in names or key in seen or row.state not in FINISHED
                        or not text(row.detail) or not duration(row.ms)):
                    return None
                result.rows.append(row)
                seen.add(key)
            return result
        except (OSError, ValueError, TypeError, KeyError, RecursionError, OverflowError):
            return None
