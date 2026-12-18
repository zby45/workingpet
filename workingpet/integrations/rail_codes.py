# -*- coding: utf-8 -*-
"""12306 公开余票查询深链构造（L1：只预填查询条件，不登录、不下单、不支付）。

职责：
1. 城市/车站名 -> 12306 三字电报码（优先使用随包 rail_data 全量表，内置少量兜底）；
2. 把“明天 / 12月20日 / 2026-12-20”等日期归一化为 YYYY-MM-DD；
3. 构造 kyfw.12306.cn/otn/leftTicket/init 查询深链。

本模块不发起任何网络请求（数据更新由开发期脚本 update_rail_data.py 完成），
便于离线运行、单元测试与 PyInstaller 打包。
"""
from __future__ import annotations

import datetime as _dt
import re
from urllib.parse import quote

try:  # 随包全量车站表（由 update_rail_data.py 生成）
    from workingpet.integrations.rail_data import STATION_CODES as _STATION_CODES
except Exception:  # pragma: no cover - 数据文件缺失时的最后兜底
    _STATION_CODES = {}

# 仅在 rail_data 不可用时生效；代码均来自 12306 官方 station_name.js 实测。
_FALLBACK_CODES = {
    "北京": "BJP",
    "上海": "SHH",
    "济南": "JNK",
    "广州": "GZQ",
    "深圳": "SZQ",
    "成都": "CDW",
    "杭州": "HZH",
    "南京": "NJH",
    "武汉": "WHN",
    "西安": "XAY",
    "重庆": "CQW",
    "天津": "TJP",
    "青岛": "QDK",
}

_CODES: "dict[str, str]" = dict(_FALLBACK_CODES)
_CODES.update(_STATION_CODES or {})

LEFT_TICKET_URL = "https://kyfw.12306.cn/otn/leftTicket/init"

_RELATIVE_DAYS = {
    "今天": 0, "今日": 0,
    "明天": 1, "明日": 1,
    "后天": 2,
    "大后天": 3,
}


def resolve_station(name: str):
    """把用户输入的城市/车站名解析为 (标准名称, 电报码)；无法可靠确定时返回 None。

    匹配顺序：精确 -> 去掉“市”后缀 -> 唯一包含匹配（避免在多个车站间猜选）。
    """
    if not name:
        return None
    key = str(name).strip()
    if not key:
        return None

    if key in _CODES:
        return key, _CODES[key]

    if key.endswith("市") and key[:-1] in _CODES:
        std = key[:-1]
        return std, _CODES[std]

    # 长度至少 2 个字才做模糊包含，且必须唯一命中，避免“京”匹配出一堆车站。
    if len(key) >= 2:
        hits = [(n, c) for n, c in _CODES.items() if key in n]
        if len(hits) == 1:
            return hits[0]

    return None


def _safe_date(year: int, month: int, day: int):
    try:
        return _dt.date(year, month, day)
    except (ValueError, TypeError):
        return None


def normalize_date(text, today=None):
    """把常见中文/数字日期归一化为 YYYY-MM-DD；无法可靠解析时返回 None。

    支持：今天/明天/后天、2026-12-20、2026/12/20、2026年12月20日、
    20261220、12月20日/12月20号、12-20（按当前年，已过则顺延一年）。
    不猜测“下周三”等需要完整日历推算的表述。
    """
    if text is None:
        return None
    s = str(text).strip()
    if not s:
        return None
    today = today or _dt.date.today()

    for word, delta in _RELATIVE_DAYS.items():
        if word in s:
            return (today + _dt.timedelta(days=delta)).isoformat()

    # 8 位连续数字：YYYYMMDD
    m = re.fullmatch(r"\s*(\d{4})(\d{2})(\d{2})\s*", s)
    if m:
        d = _safe_date(*map(int, m.groups()))
        return d.isoformat() if d else None

    # 带四位年份的分隔/中文日期：2026-12-20、2026/12/20、2026年12月20日
    m = re.search(r"(\d{4})\D{1,2}(\d{1,2})\D{1,2}(\d{1,2})", s)
    if m:
        d = _safe_date(*map(int, m.groups()))
        if d:
            return d.isoformat()

    # 仅月日：12月20日 / 12月20号
    m = re.search(r"(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]", s)
    if m:
        month, day = int(m.group(1)), int(m.group(2))
        d = _safe_date(today.year, month, day)
        if d and d < today:  # 今年该日期已过，按明年处理（常见于年末说年初日期）
            d = _safe_date(today.year + 1, month, day)
        if d:
            return d.isoformat()

    # 月-日 / 月/日（无年份）
    m = re.fullmatch(r"\s*(\d{1,2})[/-](\d{1,2})\s*", s)
    if m:
        month, day = int(m.group(1)), int(m.group(2))
        d = _safe_date(today.year, month, day)
        if d and d < today:
            d = _safe_date(today.year + 1, month, day)
        if d:
            return d.isoformat()

    return None


def build_train_url(from_city: str, to_city: str, date_text=None, today=None):
    """构造 12306 余票查询深链。

    返回 dict：
      {url, from_name, to_name, date, date_given, date_recognized}
    若任一城市无法解析为车站码，返回 None，由调用方回退到首页+剪贴板。
    给了日期文本但无法识别时 date=None、date_recognized=False（URL 不带日期）。
    """
    rf = resolve_station(from_city)
    rt = resolve_station(to_city)
    if not rf or not rt:
        return None

    from_name, from_code = rf
    to_name, to_code = rt

    date_given = bool(str(date_text or "").strip())
    date = normalize_date(date_text, today) if date_given else None
    date_recognized = True if not date_given else (date is not None)

    pairs = [
        ("linktypeid", "dc"),
        ("fs", f"{from_name},{from_code}"),
        ("ts", f"{to_name},{to_code}"),
    ]
    if date:
        pairs.append(("date", date))
    # flag 为官网查询页前端使用的固定标记；如官网调整，可在此集中更新。
    pairs.append(("flag", "N,N,Y"))

    query = "&".join(
        f"{k}={quote(str(v), safe=',')}" for k, v in pairs
    )
    return {
        "url": f"{LEFT_TICKET_URL}?{query}",
        "from_name": from_name,
        "to_name": to_name,
        "date": date,
        "date_given": date_given,
        "date_recognized": date_recognized,
    }
