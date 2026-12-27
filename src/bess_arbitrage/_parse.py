"""时间、月份与星期表达式的纯函数解析工具。

约定：
- 时间使用 ``HH:MM`` 24 小时制；结束时间允许 ``24:00``；``00:00`` 作为结束时间表示午夜。
- 星期编号：1=周一，2=周二，...，7=周日（与 ISO 星期一致）。
"""

from __future__ import annotations

import re
from functools import lru_cache

_TIME_RE = re.compile(r"^\s*(\d{1,2}):(\d{2})\s*$")


def parse_hhmm(value: object, *, is_end: bool = False) -> int:
    """将 ``HH:MM`` 字符串解析为当天分钟数 [0, 1440]。"""
    if not isinstance(value, str):
        raise ValueError(f"时间必须是 HH:MM 字符串，收到：{value!r}")
    match = _TIME_RE.match(value)
    if not match:
        raise ValueError(f"时间格式应为 HH:MM（如 08:00），收到：{value!r}")

    hour, minute = int(match.group(1)), int(match.group(2))
    if minute > 59:
        raise ValueError(f"分钟数必须在 00–59 之间，收到：{value!r}")
    if hour == 24 and minute == 0 and is_end:
        return 1440
    if not (0 <= hour <= 23):
        suffix = "（结束时间可用 24:00 表示午夜）" if is_end else ""
        raise ValueError(f"小时数必须在 00–23 之间{suffix}，收到：{value!r}")
    return hour * 60 + minute


def format_hhmm(minutes: int) -> str:
    """将分钟数格式化为 ``HH:MM``（1440 格式化为 ``24:00``）。"""
    if minutes == 1440:
        return "24:00"
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _split_tokens(expr: object) -> list[str]:
    if isinstance(expr, (int, float)) and not isinstance(expr, bool):
        expr = str(int(expr))
    if not isinstance(expr, str):
        raise ValueError(f"表达式应为字符串，收到：{expr!r}")
    normalized = (
        expr.strip()
        .replace("，", ",")
        .replace("、", ",")
        .replace("；", ",")
        .replace("~", "-")
        .replace("–", "-")
        .replace("—", "-")
    )
    tokens = [tok.strip() for tok in normalized.split(",") if tok.strip()]
    if not tokens:
        raise ValueError("表达式不能为空，可填写 all 或如 1-5,7 的编号")
    return tokens


@lru_cache(maxsize=128)
def parse_months(expr: object) -> frozenset[int]:
    """解析月份表达式，如 ``"all"``、``"1,2,12"``、``"6-9"``。"""
    if isinstance(expr, str) and expr.strip().lower() in {"all", "*", "全部", "全年"}:
        return frozenset(range(1, 13))

    months: set[int] = set()
    for token in _split_tokens(expr):
        if "-" in token:
            parts = token.split("-")
            if len(parts) != 2 or not all(p.strip().isdigit() for p in parts):
                raise ValueError(f"月份区间格式不正确：{token!r}，示例：6-9")
            start, end = int(parts[0]), int(parts[1])
            if not (1 <= start <= end <= 12):
                raise ValueError(f"月份区间须在 1–12 内且递增，收到：{token!r}")
            months.update(range(start, end + 1))
        else:
            if not token.isdigit():
                raise ValueError(f"无法识别的月份：{token!r}")
            month = int(token)
            if not (1 <= month <= 12):
                raise ValueError(f"月份须在 1–12 之间，收到：{month}")
            months.add(month)
    return frozenset(months)


@lru_cache(maxsize=128)
def parse_days(expr: object) -> frozenset[int]:
    """解析星期/日期类型表达式，返回 ISO 星期编号集合（1=周一 … 7=周日）。

    支持：``all``、``workday``（工作日）、``weekend``（周末），或 ``1-5``、``6,7`` 等编号。
    """
    if isinstance(expr, str):
        key = expr.strip().lower()
        if key in {"all", "*", "全部", "每天"}:
            return frozenset(range(1, 8))
        if key in {"workday", "weekday", "weekdays", "工作日"}:
            return frozenset(range(1, 6))
        if key in {"weekend", "weekends", "周末", "双休日"}:
            return frozenset({6, 7})

    days: set[int] = set()
    for token in _split_tokens(expr):
        if "-" in token:
            parts = token.split("-")
            if len(parts) != 2 or not all(p.strip().isdigit() for p in parts):
                raise ValueError(f"星期区间格式不正确：{token!r}，示例：1-5")
            start, end = int(parts[0]), int(parts[1])
            if not (1 <= start <= end <= 7):
                raise ValueError(f"星期区间须在 1–7 内且递增（1=周一，7=周日），收到：{token!r}")
            days.update(range(start, end + 1))
        else:
            if not token.isdigit():
                raise ValueError(
                    f"无法识别的星期表达式：{token!r}，可用 all / workday / weekend 或 1-7 数字"
                )
            day = int(token)
            if not (1 <= day <= 7):
                raise ValueError(f"星期编号须在 1–7 之间（1=周一，7=周日），收到：{day}")
            days.add(day)
    return frozenset(days)
