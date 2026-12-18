# -*- coding: utf-8 -*-
"""新动作：压缩/解压(防zip-slip)、查重、打开网址。"""

# 测试已归档到 tests/，先把项目根加入 sys.path，保证可直接 python 运行。
import sys as _wp_sys
from pathlib import Path as _WpPath
_wp_sys.path.insert(0, str(_WpPath(__file__).resolve().parents[1]))
import tempfile
import unittest.mock as mock
import zipfile
from pathlib import Path

import workingpet.execution.actions as actions
from workingpet.core.safety import BackupJournal
from workingpet.execution.runner import run_steps
from workingpet.core.events import CallbackListener

tmp = Path(tempfile.mkdtemp())

# ---- compress_files：打成 zip 且回滚能删除 ----
src = tmp / "tosrc"
src.mkdir()
(src / "a.txt").write_text("AAA", encoding="utf-8")
dest_zip = tmp / "out" / "pkg.zip"
res = actions.exec_compress_files({"source": str(src), "dest": str(dest_zip)})
assert res["ok"] is True, res
zpath = Path(res["undo"][0]["path"])
assert zpath.is_file(), "zip 应已生成"
j = BackupJournal()
j.record("compress_files", res)
j.rollback()
assert not zpath.exists(), "回滚后 zip 应被删除"

# ---- extract_archive：正常解压 + zip-slip 被拒 ----
good_zip = tmp / "good.zip"
with zipfile.ZipFile(str(good_zip), "w") as z:
    z.writestr("inner/b.txt", "BBB")
exdir = tmp / "exdir"
res2 = actions.exec_extract_archive({"archive": str(good_zip), "dest": str(exdir)})
assert res2["ok"] is True, res2
assert (exdir / "inner" / "b.txt").read_text(encoding="utf-8") == "BBB"

slip = tmp / "slip.zip"
with zipfile.ZipFile(str(slip), "w") as z:
    z.writestr("../evil.txt", "PWNED")
res3 = actions.exec_extract_archive({"archive": str(slip), "dest": str(exdir)})
assert res3["ok"] is False and "逃逸" in res3["detail"], res3
assert not (tmp / "evil.txt").exists(), "zip-slip 文件绝不能被解出"

# ---- find_duplicates：检出相同内容分组 ----
dd = tmp / "dup"
dd.mkdir(exist_ok=True)
(dd / "same1.txt").write_text("IDENTICAL", encoding="utf-8")
(dd / "same2.txt").write_text("IDENTICAL", encoding="utf-8")
(dd / "diff.txt").write_text("different", encoding="utf-8")
res4 = actions.exec_find_duplicates({"directory": str(dd)})
assert res4["ok"] is True, res4
groups = res4["duplicates"]
assert len(groups) == 1 and len(groups[0]) == 2, groups
assert res4["undo"] == [], "查重必须零副作用"

# ---- open_url：补 https 且调用 webbrowser，不真开浏览器 ----
with mock.patch("webbrowser.open") as mopen:
    res5 = actions.exec_open_url({"url": "www.baidu.com"})
    assert res5["ok"] is True, res5
    assert mopen.call_args[0][0] == "https://www.baidu.com", mopen.call_args

# ---- 经 runner 端到端：查重+打开(open被mock) 不阻断 ----
lis = CallbackListener()
with mock.patch("webbrowser.open"):
    r = run_steps([
        {"action": "find_duplicates", "params": {"directory": str(dd)}},
        {"action": "open_url", "params": {"url": "example.com"}},
    ], listener=lis)
assert [x["status"] for x in r] == ["ok", "ok"], [x["status"] for x in r]

print("test_new_actions 全部断言通过")
