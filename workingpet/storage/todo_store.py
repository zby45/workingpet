# -*- coding: utf-8 -*-
"""待办清单：本地增删查与到期提醒，数据存 agent_data/todos.json。

与定点提醒（reminder_store）区分：待办带完成状态与可选截止时间，
完成后归档；到期未完成的条目在调度扫描时提醒，notified 标记避免重复打扰。
"""
import datetime
import uuid
from pathlib import Path

import workingpet.core.config as config
from workingpet.core.json_store import JsonStore


def _file() -> Path:
    return Path(config.DATA_DIR) / "todos.json"


_store = JsonStore(_file, list)


def load_all() -> list:
    data = _store.load()
    return data if isinstance(data, list) else []


def _save_all(items: list) -> None:
    _store.save(items)


def add(content: str, due: str = "") -> dict:
    items = load_all()
    item = {
        "id": uuid.uuid4().hex[:8],
        "content": str(content).strip(),
        "due": str(due or "").strip(),
        "done": False,
        "created_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "notified": False,
    }
    items.append(item)
    _save_all(items)
    return item


def list_active() -> list:
    return [i for i in load_all() if not i.get("done")]


def mark_done(key: str) -> bool:
    """按 1-based 序号（针对未完成列表）或条目 ID 标记完成。"""
    items = load_all()
    key = str(key or "").strip()
    if not key:
        return False
    active = [i for i in items if not i.get("done")]
    target = None
    if key.isdigit():
        n = int(key)
        if 1 <= n <= len(active):
            target = active[n - 1]
    if target is None:
        target = next((i for i in active if i.get("id") == key), None)
    if target is None:
        target = next((i for i in active if i.get("content", "") == key), None)
    if target is None:
        return False
    target["done"] = True
    _save_all(items)
    return True


def _parse_due(value: str):
    if not value:
        return None
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%H:%M"):
        try:
            dt = datetime.datetime.strptime(value.strip(), fmt)
            if fmt == "%H:%M":
                today = datetime.date.today()
                dt = dt.replace(year=today.year, month=today.month, day=today.day)
            return dt
        except ValueError:
            continue
    return None


def due_items(now: datetime.datetime = None) -> list:
    """返回截止时间已到、未完成且尚未提醒的待办。"""
    now = now or datetime.datetime.now()
    items = load_all()
    hit = []
    changed = False
    for i in items:
        if i.get("done") or i.get("notified"):
            continue
        dt = _parse_due(i.get("due", ""))
        if dt is not None and dt <= now:
            i["notified"] = True
            hit.append(i)
            changed = True
    if changed:
        _save_all(items)
    return hit


def clear_done() -> int:
    items = load_all()
    kept = [i for i in items if not i.get("done")]
    removed = len(items) - len(kept)
    _save_all(kept)
    return removed
