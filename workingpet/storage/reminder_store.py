# -*- coding: utf-8 -*-
"""轻量提醒事项：一次性 / 每日定点提醒，数据存 agent_data/reminders.json。"""
import datetime
from pathlib import Path

import workingpet.core.config as config
from workingpet.core.json_store import JsonStore


def _file():
    return Path(config.DATA_DIR) / "reminders.json"


_store = JsonStore(_file, list)


def load_all():
    data = _store.load()
    return data if isinstance(data, list) else []


def _save_all(items):
    _store.save(items)


def add_reminder(hhmm, text, repeat=False):
    items = load_all()
    items.append({"time": hhmm, "text": text, "repeat": bool(repeat),
                  "date": datetime.date.today().isoformat()})
    _save_all(items)


def due_now(hhmm):
    """返回当前分钟到期的提醒，并清理一次性的。"""
    today = datetime.date.today().isoformat()
    items = load_all()
    hit, keep = [], []
    for it in items:
        if it.get("time") == hhmm and (it.get("repeat")
                                        or it.get("date") == today):
            hit.append(it)
            if it.get("repeat"):
                keep.append(it)
        else:
            keep.append(it)
    if len(keep) != len(items):
        _save_all(keep)
    return hit
