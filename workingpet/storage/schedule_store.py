# -*- coding: utf-8 -*-
"""定时任务存储：每个任务 = {id, time(HH:MM), text(到点指令), last_run_date}。

到点策略：每分钟检查一次，到点当天只提醒一次（last_run_date 标记）；
提醒后【不自动执行】，由桌宠把指令预填到输入框、用户回车确认，安全可控。
"""
from datetime import datetime
from typing import Dict, List

import workingpet.core.config as config
from workingpet.core.json_store import JsonStore


def _path():
    return config.DATA_DIR / "schedule.json"


_store = JsonStore(_path, lambda: {"jobs": []})


def load() -> List[Dict]:
    data = _store.load()
    jobs = data.get("jobs", []) if isinstance(data, dict) else []
    if not isinstance(jobs, list):
        jobs = []
    # 兼容旧数据：条目缺 id 时补上并立即落盘，保证后续删除可精确定位
    changed = False
    for i, j in enumerate(jobs):
        if not j.get("id"):
            j["id"] = f"{i + 1}-{datetime.now().strftime('%H%M%S')}"
            changed = True
    if changed:
        save(jobs)
    return jobs


def save(jobs: List[Dict]) -> None:
    _store.save({"jobs": jobs})


def add_job(time_hm: str, text: str, weekdays=None) -> None:
    """weekdays: 可迭代的星期，0=周一 ... 6=周日；None/空 = 每天。"""
    jobs = load()
    jobs.append({
        "id": f"{len(jobs) + 1}-{datetime.now().strftime('%H%M%S')}",
        "time": time_hm,
        "text": text,
        "weekdays": [int(w) for w in (weekdays or [])],
        "last_run_date": "",
    })
    save(jobs)


def remove_job(jid: str) -> None:
    save([j for j in load() if j.get("id") != jid])


def remove_at(index: int) -> None:
    """按列表行索引删除（兼容缺 id 的旧条目）。"""
    jobs = load()
    if 0 <= index < len(jobs):
        jobs.pop(index)
        save(jobs)


def due_jobs(now: datetime = None) -> List[Dict]:
    """返回此刻到点、且今天尚未提醒的任务；同时把它们标记为今天已提醒。"""
    now = now or datetime.now()
    today = now.strftime("%Y-%m-%d")
    hm = now.strftime("%H:%M")
    jobs = load()
    due = []
    changed = False
    for j in jobs:
        wd = j.get("weekdays") or []
        if wd and now.weekday() not in wd:
            continue
        if j.get("time") == hm and j.get("last_run_date") != today:
            j["last_run_date"] = today
            due.append(j)
            changed = True
    if changed:
        save(jobs)
    return due
