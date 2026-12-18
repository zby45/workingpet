# -*- coding: utf-8 -*-
"""json_store 统一存储层 + 三个业务 store 复用的离线测试。

可直接 `python test_json_store.py` 运行，也可被 pytest 收集。
所有数据写入临时目录，不触碰真实 agent_data。
"""
import os
import sys
import tempfile
import threading
from pathlib import Path

os.environ.setdefault("WORKPET_FS_MODE", "sandbox")

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import workingpet.core.config as config
from workingpet.core.json_store import JsonStore  # noqa: E402

PASS = 0
FAIL = 0


def check(cond, msg):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  [PASS]", msg)
    else:
        FAIL += 1
        print("  [FAIL]", msg)


def _tmpdir():
    d = tempfile.mkdtemp(prefix="wp_json_store_")
    return Path(d)


def test_default_and_roundtrip():
    print("test_default_and_roundtrip")
    d = _tmpdir()
    s = JsonStore(d / "a.json", list)
    check(s.load() == [], "文件不存在时返回 list 默认值")
    s.save([{"x": 1}, "中文"])
    again = JsonStore(d / "a.json", list)
    data = again.load()
    check(data == [{"x": 1}, "中文"], "保存后可读回且中文不转义")
    check((d / "a.json").exists(), "目标文件存在")


def test_dict_factory():
    print("test_dict_factory")
    d = _tmpdir()
    s = JsonStore(d / "s.json", lambda: {"jobs": []})
    check(s.load() == {"jobs": []}, "dict 工厂默认值正确")
    s.save({"jobs": [1, 2]})
    check(s.load() == {"jobs": [1, 2]}, "dict 数据往返正确")


def test_corrupt_quarantine():
    print("test_corrupt_quarantine")
    d = _tmpdir()
    f = d / "bad.json"
    f.write_text("{这不是合法JSON", encoding="utf-8")
    s = JsonStore(f, list)
    check(s.load() == [], "损坏文件返回默认值而不是抛异常")
    backups = list(d.glob("bad.json.corrupt-*"))
    check(len(backups) == 1, "损坏原文件已备份为 .corrupt-时间戳")
    if backups:
        check("不是合法JSON" in backups[0].read_text(encoding="utf-8"),
              "备份保留原始损坏内容")
    # 返回默认值后不应立即覆盖备份；只有显式 save 才写新文件
    check(not f.exists(), "原损坏文件已被改名移走")


def test_atomic_write_no_tmp_leftover():
    print("test_atomic_write_no_tmp_leftover")
    d = _tmpdir()
    f = d / "atom.json"
    s = JsonStore(f, list)
    for i in range(5):
        s.save([i])
    leftovers = list(d.glob(".tmp_*.json"))
    check(not leftovers, "多次写入后无临时文件残留")
    check(s.load() == [4], "最终内容为最后一次写入")


def test_dynamic_path_provider():
    print("test_dynamic_path_provider")
    d = _tmpdir()
    target = {"p": str(d / "one.json")}
    s = JsonStore(lambda: target["p"], list)
    s.save(["one"])
    target["p"] = str(d / "two.json")
    check(s.load() == [], "路径切换后新文件返回默认值")
    s.save(["two"])
    target["p"] = str(d / "one.json")
    check(s.load() == ["one"], "切回原路径数据仍在（路径动态解析）")


def test_concurrent_update_locked():
    print("test_concurrent_update_locked")
    d = _tmpdir()
    s = JsonStore(d / "c.json", list)

    def worker():
        for _ in range(20):
            s.update(lambda data: data.append(1))

    threads = [threading.Thread(target=worker) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    check(len(s.load()) == 200, "10 线程各 20 次读改写无丢失（锁串行化）")


def test_business_stores_smoke():
    print("test_business_stores_smoke")
    d = _tmpdir()
    old_data_dir = config.DATA_DIR
    config.DATA_DIR = d
    try:
        import workingpet.storage.todo_store as todo_store
        import workingpet.storage.reminder_store as reminder_store
        import workingpet.storage.schedule_store as schedule_store
        check(todo_store._file() == d / "todos.json", "todo 路径动态指向临时目录")

        item = todo_store.add("写实验报告", "2026-12-31 23:59")
        check(bool(item.get("id")), "todo.add 返回带 id 的条目")
        check(len(todo_store.list_active()) == 1, "未完成列表为 1")
        check(todo_store.mark_done(1) is True, "按序号完成待办")
        check(todo_store.clear_done() == 1, "清理已完成返回 1 条")
        check(todo_store.load_all() == [], "清理后为空并已落盘")

        reminder_store.add_reminder("08:30", "晨会", False)
        rem = reminder_store.load_all()
        check(len(rem) == 1 and rem[0]["text"] == "晨会", "reminder 写入/读取正常")

        schedule_store.add_job("09:00", "站会", [0, 1])
        jobs = schedule_store.load()
        check(len(jobs) == 1 and jobs[0].get("id"), "schedule 写入并自动补 id")
        jid = jobs[0]["id"]
        schedule_store.remove_job(jid)
        check(schedule_store.load() == [], "schedule 按 id 删除正常")

        # 三个 JSON 均落在临时 DATA_DIR
        for name in ("todos.json", "reminders.json", "schedule.json"):
            check((d / name).exists(), f"{name} 已落盘")
    finally:
        config.DATA_DIR = old_data_dir


def main():
    tests = [v for k, v in sorted(globals().items())
             if k.startswith("test_") and callable(v)]
    for t in tests:
        t()
    print(f"\nSUMMARY pass={PASS} fail={FAIL}")
    if FAIL:
        sys.exit(1)
    print("test_json_store 全部通过")


if __name__ == "__main__":
    main()
