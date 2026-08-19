"""查询理解：时间表达解析 + 实体链接。全部确定性规则，零 LLM、零网络。"""
from __future__ import annotations

import re
import sqlite3
from datetime import date, datetime, timedelta

from ..fts import fts_query

CN_NUM = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8,
          "九": 9, "两": 2, "十": 10, "十一": 11, "十二": 12}
WEEKDAY = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6}


def _cn_int(s: str) -> int | None:
    s = s.strip()
    if s.isdigit():
        return int(s)
    return CN_NUM.get(s)


def _day_bounds(d: date) -> tuple[datetime, datetime]:
    start = datetime(d.year, d.month, d.day).astimezone()
    return start, start + timedelta(days=1)


def parse_time_expr(text: str, now: datetime | None = None) -> tuple[str, str] | None:
    """从中文问题中解析时间窗，返回 (start_iso, end_iso)；无时间表达返回 None。"""
    now = now or datetime.now().astimezone()
    today = now.date()

    def win(start_ago: int, length: int = 1) -> tuple[str, str]:
        """窗口 = [today-start_ago, today-start_ago+length)，单位天。"""
        s = today - timedelta(days=start_ago)
        sdt = datetime(s.year, s.month, s.day).astimezone()
        return (sdt.isoformat(timespec="seconds"),
                (sdt + timedelta(days=length)).isoformat(timespec="seconds"))

    m = re.search(r"(?:最近|近|过去)\s*(\d+|[一二两三四五六七八九十]+)\s*[天日]", text)
    if m:
        n = _cn_int(m.group(1))
        return win((n or 7) - 1, n or 7)
    if re.search(r"最近|近期|前段时间", text):
        return win(29, 30)

    m = re.search(r"(\d+|[一二两三四十]+)\s*(天|日)前", text)
    if m:
        n = _cn_int(m.group(1)) or 1
        return win(n, 1)

    m = re.search(r"(\d+|[一二三四五六七八九十]+)\s*(个?月|个月)前", text)
    if m:
        n = _cn_int(m.group(1)) or 1
        start_d = (today - timedelta(days=30 * n)).replace(day=1)
        end_d = today
        s = datetime(start_d.year, start_d.month, start_d.day).astimezone()
        e = datetime(end_d.year, end_d.month, end_d.day).astimezone()
        return s.isoformat(timespec="seconds"), e.isoformat(timespec="seconds")

    m = re.search(r"(\d+)\s*周前", text)
    if m:
        n = int(m.group(1))
        return win(7 * n, 7)

    if "前天" in text:
        return win(2, 1)
    if "昨天" in text or "昨日" in text:
        return win(1, 1)
    if "今天" in text or "今日" in text:
        return win(0, 1)

    m = re.search(r"上(?:个)?(?:周|星期)([一二三四五六日天])", text)
    if m:
        wd = WEEKDAY[m.group(1)]
        delta = (today.weekday() - wd) % 7
        if delta == 0:
            delta = 7
        d = today - timedelta(days=delta)
        s, e = _day_bounds(d)
        return s.isoformat(timespec="seconds"), e.isoformat(timespec="seconds")
    if re.search(r"上(?:个)?(?:周|星期)(?![一二三四五六日天])", text) or "上周" in text:
        monday = today - timedelta(days=today.weekday() + 7)
        s = datetime(monday.year, monday.month, monday.day).astimezone()
        return s.isoformat(timespec="seconds"), (s + timedelta(days=7)).isoformat(timespec="seconds")
    if re.search(r"这(?:个)?(?:周|星期)|本周", text):
        monday = today - timedelta(days=today.weekday())
        s = datetime(monday.year, monday.month, monday.day).astimezone()
        return s.isoformat(timespec="seconds"), (s + timedelta(days=7)).isoformat(timespec="seconds")

    m = re.search(r"去?(\d{1,2})\s*月\s*(\d{1,2})\s*[号日]?", text)
    if m:
        mon, day = int(m.group(1)), int(m.group(2))
        year = today.year
        try:
            d = date(year, mon, day)
            if d > today:
                d = date(year - 1, mon, day)
        except ValueError:
            d = None
        if d:
            s, e = _day_bounds(d)
            return s.isoformat(timespec="seconds"), e.isoformat(timespec="seconds")

    if "去年" in text:
        s = datetime(today.year - 1, 1, 1).astimezone()
        e = datetime(today.year, 1, 1).astimezone()
        return s.isoformat(timespec="seconds"), e.isoformat(timespec="seconds")
    if "今年" in text:
        s = datetime(today.year, 1, 1).astimezone()
        return s.isoformat(timespec="seconds"), now.isoformat(timespec="seconds")
    m = re.search(r"上(?:个)?月", text)
    if m:
        first_this = datetime(today.year, today.month, 1).astimezone()
        prev_end = first_this - timedelta(seconds=1)
        prev_start = datetime(prev_end.year, prev_end.month, 1).astimezone()
        return prev_start.isoformat(timespec="seconds"), first_this.isoformat(timespec="seconds")
    m = re.search(r"这(?:个)?月|本月", text)
    if m:
        s = datetime(today.year, today.month, 1).astimezone()
        return s.isoformat(timespec="seconds"), now.isoformat(timespec="seconds")

    return None


def link_entities(conn: sqlite3.Connection, text: str, limit: int = 5) -> list[sqlite3.Row]:
    """实体链接：问题中的词命中实体名/别名（FTS + 全名字面匹配兜底）。"""
    hits: dict[str, sqlite3.Row] = {}
    q = fts_query(text)
    if q:
        rows = conn.execute(
            "SELECT e.uid, e.name, e.aliases FROM entities_fts f "
            "JOIN entities e ON e.id=f.rowid WHERE entities_fts MATCH ? LIMIT 20", (q,)).fetchall()
        for r in rows:
            aliases = [r["name"]] + list(__import__("json").loads(r["aliases"] or "[]"))
            if any(a and a in text for a in aliases):
                hits[r["uid"]] = r
    if not hits:
        rows = conn.execute("SELECT uid, name, aliases FROM entities LIMIT 2000").fetchall()
        for r in rows:
            import json as _json
            aliases = [r["name"]] + _json.loads(r["aliases"] or "[]")
            if any(a and len(a) >= 2 and a in text for a in aliases):
                hits[r["uid"]] = r
                if len(hits) >= limit:
                    break
    return list(hits.values())[:limit]


def normalize_query(query: str, entity_names: list[str]) -> str:
    """查询归一化（多样性统计用）：实体名替换为占位符。"""
    norm = query
    for name in sorted(entity_names, key=len, reverse=True):
        norm = norm.replace(name, "<ENT>")
    return norm
