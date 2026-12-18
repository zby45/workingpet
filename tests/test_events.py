# -*- coding: utf-8 -*-
"""执行事件接口测试：成功路径事件序列 + 失败回滚事件序列。"""
import sys
import tempfile
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import workingpet.execution.actions as actions
from workingpet.core.events import CallbackListener
from workingpet.execution.runner import run_steps


def main():
    tmp = Path(tempfile.mkdtemp())

    # ---------- 成功路径：移动文件 ----------
    src, dst = tmp / "src", tmp / "dst"
    src.mkdir()
    (src / "a.txt").write_text("hello", encoding="utf-8")
    steps = [{
        "action": "move_files",
        "params": {"source": str(src), "pattern": "*.txt", "dest": str(dst)},
    }]
    lis = CallbackListener()
    results = run_steps(steps, listener=lis)
    assert results and results[0]["status"] == "ok", results
    names = lis.names()
    for need in ("run_started", "step_started", "step_attempt",
                "step_succeeded", "run_finished"):
        assert need in names, f"成功路径缺少事件 {need}：{names}"
    assert (dst / "a.txt").exists(), "文件应已移动"
    # run_finished 应为成功
    fin = [p for n, p in lis.events if n == "run_finished"][0]
    assert fin["success"] is True

    # ---------- 失败路径：注入必失败动作，应触发失败+回滚事件 ----------
    def boom(params):
        raise RuntimeError("故意失败")

    saved = actions.ACTIONS.get("__test_fail__")
    actions.ACTIONS["__test_fail__"] = {"exec": boom,
                                       "verify": lambda p, r: (True, "")}
    try:
        lis2 = CallbackListener()
        bad = [{"action": "__test_fail__", "params": {}}]
        results2 = run_steps(bad, listener=lis2)
        assert results2[0]["status"] == "failed"
        names2 = lis2.names()
        for need in ("step_failed", "rollback_started", "rollback_finished"):
            assert need in names2, f"失败路径缺少事件 {need}：{names2}"
        fin2 = [p for n, p in lis2.events if n == "run_finished"][0]
        assert fin2["success"] is False
    finally:
        if saved is None:
            actions.ACTIONS.pop("__test_fail__", None)
        else:
            actions.ACTIONS["__test_fail__"] = saved

    # ---------- 不传 listener 时行为与旧版一致 ----------
    src2 = tmp / "src2"
    src2.mkdir()
    (src2 / "b.txt").write_text("x", encoding="utf-8")
    r3 = run_steps([{
        "action": "move_files",
        "params": {"source": str(src2), "pattern": "*.txt",
                   "dest": str(tmp / "dst2")},
    }])
    assert r3[0]["status"] == "ok"

    print("[PASS] test_events：成功事件序列、失败回滚事件、默认兼容 全部通过")


if __name__ == "__main__":
    main()
