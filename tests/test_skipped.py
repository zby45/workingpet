# -*- coding: utf-8 -*-
"""skipped 三态：幂等/无操作自动跳过、不回滚、不阻断后续、无 failed 即成功。"""

# 测试已归档到 tests/，先把项目根加入 sys.path，保证可直接 python 运行。
import sys as _wp_sys
from pathlib import Path as _WpPath
_wp_sys.path.insert(0, str(_WpPath(__file__).resolve().parents[1]))
import tempfile
from pathlib import Path

from workingpet.execution.runner import run_steps
from workingpet.core.events import CallbackListener

tmp = Path(tempfile.mkdtemp())

# 场景1：目录已存在 -> skipped（不报错、不重复建）
d1 = tmp / "论文资料"
d1.mkdir()
lis1 = CallbackListener()
r1 = run_steps([{"action": "create_folder", "params": {"path": str(d1)}}],
               listener=lis1)
assert r1[0]["status"] == "skipped", r1
assert "已存在" in r1[0]["detail"]
assert "step_skipped" in lis1.names()
assert "step_failed" not in lis1.names()

# 场景2：move 没有匹配文件 -> skipped，源文件原样保留、不报错
(src := tmp / "src").mkdir()
(src / "a.txt").write_text("x", encoding="utf-8")
r2 = run_steps([{"action": "move_files",
                 "params": {"source": str(src), "pattern": "*.pdf",
                            "dest": str(tmp / "dst")}}],
               listener=CallbackListener())
assert r2[0]["status"] == "skipped", r2
assert (src / "a.txt").exists(), "未匹配文件不应被动"

# 场景3：ok + skipped 混合 -> 无 failed 即成功
r3 = run_steps([
    {"action": "create_folder", "params": {"path": str(tmp / "newdir")}},   # ok
    {"action": "create_folder", "params": {"path": str(tmp / "newdir")}},   # skipped
], listener=CallbackListener())
assert [x["status"] for x in r3] == ["ok", "skipped"], [x["status"] for x in r3]
assert all(x["status"] != "failed" for x in r3)

# 场景4：skipped 不写回滚日志；真 ok 步在失败时仍被正确回滚
wf = tmp / "note.txt"
wf.write_text("OLD", encoding="utf-8")
r4 = run_steps([
    {"action": "write_text_file", "params": {"file": str(wf), "content": "NEW",
                                             "mode": "overwrite"}},          # ok, undo=OLD
    {"action": "create_folder", "params": {"path": str(tmp / "rollme2")}},  # ok
    {"action": "create_folder", "params": {"path": str(tmp / "rollme2")}},  # skipped
    {"action": "fill_excel", "params": {"file": str(tmp / "不存在.xlsx"),
                                        "entries": [{"address": "A1", "value": "x"}]}},  # failed
], listener=CallbackListener())
assert r4[-1]["status"] == "failed", r4[-1]
assert wf.read_text(encoding="utf-8") == "OLD", "真 ok 步应被回滚恢复"

print("test_skipped 全部断言通过")
