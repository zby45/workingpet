# -*- coding: utf-8 -*-
"""find_files / batch_rename 两个新动作离线测试。"""
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from workingpet.execution.actions import exec_find_files, verify_find_files, exec_batch_rename
from workingpet.core.safety import BackupJournal, check_path_safety
from workingpet.execution.runner import PATH_PARAMS
from workingpet.brain.schema import validate_plan
from workingpet.brain.llm_client import LLMClient
from workingpet.brain.router import IntentRouter

fail = 0


def check(name, cond):
    global fail
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        fail += 1


def make(root, name):
    f = root / name
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("x", encoding="utf-8")
    return f


tmp = Path(tempfile.mkdtemp(prefix="fb_"))
try:
    d = tmp / "下载"
    make(d, "报告一.pdf"); make(d, "报告二.pdf"); make(d, "照片.png")
    make(d / "子目录", "深层报告.pdf")  # 递归应能找到，非递归找不到

    # ---- find_files ----
    r = exec_find_files({"directory": str(d), "pattern": "*.pdf", "recursive": True})
    check("递归查找 *.pdf 找到 3 个（含子目录）", len(r["found"]) == 3)
    ok, _ = verify_find_files({}, r)
    check("查找结果校验通过", ok)

    r2 = exec_find_files({"directory": str(d), "pattern": "*.pdf", "recursive": False})
    check("非递归查找 *.pdf 只找到顶层 2 个", len(r2["found"]) == 2)

    r3 = exec_find_files({"directory": str(d), "keyword": "报告"})
    check("关键词「报告」命中 3 个（含子目录同名）", len(r3["found"]) == 3)

    r4 = exec_find_files({"directory": str(d), "pattern": "*.docx"})
    check("无匹配返回 0 个且 ok", r4["ok"] and len(r4["found"]) == 0)
    check("查找是只读操作（undo 为空）", r["undo"] == [])
    check("目录不存在安全处理", exec_find_files({"directory": str(tmp / "x")})["ok"])

    # ---- batch_rename replace ----
    d2 = tmp / "文档"
    make(d2, "新建文档1.docx"); make(d2, "新建文档2.docx"); make(d2, "笔记.txt")
    rb = exec_batch_rename({"directory": str(d2), "mode": "replace",
                            "find": "新建", "replace": "课程"})
    check("替换模式改了 2 个文件名",
          (d2 / "课程文档1.docx").exists() and (d2 / "课程文档2.docx").exists()
          and (d2 / "笔记.txt").exists())
    # 回滚
    j = BackupJournal(); j.record("batch_rename", rb); errs = j.rollback()
    check("替换改名可回滚（恢复原名）",
          (d2 / "新建文档1.docx").exists() and errs == [])
    check("替换保留扩展名（不会把 docx 改掉）",
          all(f.suffix == ".docx" for f in d2.glob("*.docx")))

    # 缺少 find 报错
    rb_err = exec_batch_rename({"directory": str(d2), "mode": "replace"})
    check("replace 缺 find 时安全报错", not rb_err["ok"])

    # ---- batch_rename sequence ----
    d3 = tmp / "照片"
    make(d3, "a.jpg"); make(d3, "b.png"); make(d3, "c.jpg")
    rs = exec_batch_rename({"directory": str(d3), "mode": "sequence",
                            "prefix": "旅行", "start": 1, "digits": 2})
    check("统一编号生成 旅行01/02/03 且保留各自扩展名",
          (d3 / "旅行01.jpg").exists() and (d3 / "旅行02.png").exists()
          and (d3 / "旅行03.jpg").exists())
    j2 = BackupJournal(); j2.record("batch_rename", rs); e2 = j2.rollback()
    check("编号改名可回滚",
          (d3 / "a.jpg").exists() and (d3 / "b.png").exists() and e2 == [])

    # ---- 安全 / Schema ----
    check("两个动作均登记路径安全字段",
          PATH_PARAMS.get("find_files") == ["directory"]
          and PATH_PARAMS.get("batch_rename") == ["directory"])
    check("危险目录查找被拦截", len(check_path_safety([r"C:\WINDOWS"])) == 1)
    plan = {"task": "t", "missing_info": [], "steps": [
        {"action": "find_files", "params": {"directory": str(d)}},
        {"action": "batch_rename", "params": {"directory": str(d2), "mode": "replace"}}]}
    check("两个动作通过 Schema 校验", validate_plan(plan) == [])

    # ---- 路由 ----
    router = IntentRouter()
    check("『找一下下载里的pdf』路由到 desktop_task",
          router.classify("帮我找一下下载里的pdf")[0] == "desktop_task")
    check("『把文件名里的A换成B』路由到 desktop_task",
          router.classify("把桌面文件名里的新建换成课程")[0] == "desktop_task")

    # ---- Mock ----
    mock = LLMClient(use_mock=True)
    s = mock.parse("帮我找一下下载里的 pdf")["steps"][0]
    check("Mock 查找 pdf → find_files/*.pdf",
          s["action"] == "find_files" and s["params"]["pattern"] == "*.pdf")
    sk = mock.parse("在文档里找包含报告的文件")["steps"][0]
    check("Mock 关键词查找 → find_files/keyword=报告",
          sk["action"] == "find_files" and sk["params"]["keyword"] == "报告")
    ss = mock.parse("把下载里的图片重命名为旅行加序号")["steps"][0]
    check("Mock 统一编号 → batch_rename/sequence/旅行",
          ss["action"] == "batch_rename" and ss["params"]["mode"] == "sequence"
          and ss["params"]["prefix"] == "旅行")
    sr = mock.parse("把桌面文件名里的新建换成课程")["steps"][0]
    check("Mock 查找替换 → batch_rename/replace",
          sr["action"] == "batch_rename" and sr["params"]["mode"] == "replace"
          and sr["params"]["find"] == "新建" and sr["params"]["replace"] == "课程")

finally:
    shutil.rmtree(tmp, ignore_errors=True)

print(f"\n失败数: {fail}")
sys.exit(1 if fail else 0)
