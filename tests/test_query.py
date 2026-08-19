"""时间表达解析：表驱动覆盖主要中文模式。"""
from datetime import datetime

from brainnet.recall.query import parse_time_expr

NOW = datetime(2026, 8, 19, 15, 0)  # 周三


def _d(s: str) -> str:
    return s[:10]


def test_today():
    assert _d(parse_time_expr("今天我做了什么", NOW)[0]) == "2026-08-19"


def test_yesterday():
    assert _d(parse_time_expr("昨天发生了什么", NOW)[0]) == "2026-08-18"


def test_day_before_yesterday():
    assert _d(parse_time_expr("前天呢", NOW)[0]) == "2026-08-17"


def test_last_week_specific_day():
    # 2026-08-19 是周三，上周三 = 08-12
    assert _d(parse_time_expr("上周三见的张力", NOW)[0]) == "2026-08-12"


def test_last_week_range():
    s, e = parse_time_expr("上周都在忙什么", NOW)
    assert _d(s) == "2026-08-10"      # 周一
    assert _d(e) == "2026-08-17"


def test_this_month():
    s, _ = parse_time_expr("这个月记录了什么", NOW)
    assert _d(s) == "2026-08-01"


def test_last_month():
    s, e = parse_time_expr("上个月我提过什么计划", NOW)
    assert _d(s) == "2026-07-01" and _d(e) == "2026-08-01"


def test_recent_n_days():
    s, e = parse_time_expr("最近7天有什么事", NOW)
    assert _d(s) == "2026-08-13" and _d(e) == "2026-08-20"


def test_recent_default():
    s, _ = parse_time_expr("最近过得怎么样", NOW)
    assert _d(s) == "2026-07-21"      # 近30天


def test_n_days_ago():
    assert _d(parse_time_expr("3天前说过去哪", NOW)[0]) == "2026-08-16"


def test_explicit_date():
    assert _d(parse_time_expr("8月12号聊了什么", NOW)[0]) == "2026-08-12"


def test_this_year():
    s, e = parse_time_expr("今年有什么大决定", NOW)
    assert _d(s) == "2026-01-01" and _d(e) == "2026-08-19"


def test_no_time_expr():
    assert parse_time_expr("张三是做什么的", NOW) is None
