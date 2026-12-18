# -*- coding: utf-8 -*-
"""organize_files 文件夹智能整理动作离线测试。"""
import datetime
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from workingpet.execution.actions import ACTIONS, exec_organize_files, verify_organize_files
from workingpet.core.safety import BackupJournal, check_path_safety
from workingpet.execution.runner import PATH_PARAMS
from workingpet.brain.schema import validate_plan
from workingpet.brain.llm_client import LLMClient

fail = 0


def check(name, cond):
    global fail
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        fail += 1


def make(root, name, mtime=None):
    f = root / name
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("x", encoding="utf-8")
    if mtime:
        import os
        os.utime(f, (mtime, mtime))
    return f


tmp = Path(tempfile.mkdtemp(prefix="org_"))
try:
    # 1) 按类型分类
    d = tmp / "下载"
    files = ["报告.pdf", "照片.png", "数据.xlsx", "演示.pptx", "压缩.zip",
             "安装.exe", "电影.mp4", "歌曲.mp3", "脚本.py", "无后缀", "笔记.TXT"]
    for n in files:
        make(d, n)
    # 临时文件应被跳过
    make(d, "未下完.crdownload")
    # 已有子目录不应被动
    keep_dir = d / "我的目录"
    keep_dir.mkdir()
    make(keep_dir, "里面.pdf")

    res = exec_organize_files({"directory": str(d), "by": "type"})
    expect = {"报告.pdf": "文档", "照片.png": "图片", "数据.xlsx": "表格",
              "演示.pptx": "演示", "压缩.zip": "压缩包", "安装.exe": "安装包",
              "电影.mp4": "视频", "歌曲.mp3": "音频", "脚本.py": "代码",
              "无后缀": "其他", "笔记.TXT": "文档"}
    ok_class = all((d / cat / n).exists() for n, cat in expect.items())
    check("按类型归类正确（11 个文件，含大写扩展名）", ok_class)
    check("临时文件 .crdownload 被跳过，留在顶层", (d / "未下完.crdownload").exists())
    check("已有子目录及其内容不被改动", (keep_dir / "里面.pdf").exists())
    ok, detail = verify_organize_files({"directory": str(d), "by": "type"}, res)
    check("校验函数通过", ok)

    # 2) 幂等：再跑一次，移动 0 个
    res2 = exec_organize_files({"directory": str(d), "by": "type"})
    check("重复执行幂等（第二次移动 0 个文件）",
          len([u for u in res2["undo"] if not isinstance(u, dict)]) == 0)

    # 3) 回滚：文件全部归位，新建空目录被删除
    j = BackupJournal()
    j.record("organize_files", res)
    errs = j.rollback()
    back = all((d / n).exists() for n in expect)
    check("回滚后文件全部回到顶层", back and errs == [])
    check("回滚后本次新建的空分类目录已删除",
          not (d / "图片").exists() and not (d / "文档").exists())
    check("回滚后临时文件与原目录仍在",
          (d / "未下完.crdownload").exists() and keep_dir.exists())

    # 4) 非空分类目录回滚时保留（模拟用户又放了文件）
    res3 = exec_organize_files({"directory": str(d), "by": "type"})
    pic = d / "图片"
    make(pic, "用户后来放的.png")  # 额外文件，使图片目录回滚后非空
    j2 = BackupJournal()
    j2.record("organize_files", res3)
    j2.rollback()
    check("回滚时非空分类目录被保留（不破坏用户文件）",
          pic.exists() and (pic / "用户后来放的.png").exists())

    # 5) 按月份分类
    d2 = tmp / "下载2"
    t_old = datetime.datetime(2025, 3, 10).timestamp()
    t_new = datetime.datetime(2026, 9, 5).timestamp()
    make(d2, "a.pdf", t_old)
    make(d2, "b.png", t_new)
    res4 = exec_organize_files({"directory": str(d2), "by": "date"})
    check("按修改月份归类正确（2025-03 / 2026-09）",
          (d2 / "2025-03" / "a.pdf").exists() and (d2 / "2026-09" / "b.png").exists())
    check("非法 by 值安全回退为 type",
          exec_organize_files({"directory": str(d2), "by": "xxx"})["ok"])

    # 6) 不存在目录安全跳过
    check("目录不存在时安全跳过",
          exec_organize_files({"directory": str(tmp / "不存在")})["ok"])

    # 7) 安全路径登记 + 危险目录拦截
    check("organize_files 已登记路径安全字段", PATH_PARAMS.get("organize_files") == ["directory"])
    check("系统目录被危险路径拦截", len(check_path_safety([r"C:\WINDOWS"])) == 1)
    check("磁盘根目录被危险路径拦截", len(check_path_safety(["D:"])) == 1)

    # 8) Schema 校验通过
    plan = {"task": "整理", "missing_info": [],
            "steps": [{"action": "organize_files",
                       "params": {"directory": str(d), "by": "type"}}]}
    check("organize_files 计划通过 Schema 校验", validate_plan(plan) == [])

    # 9) Mock 离线解析
    mock = LLMClient(use_mock=True)
    p1 = mock.parse("帮我整理一下下载文件夹")
    s1 = p1["steps"][0]
    check("Mock 识别『整理下载文件夹』→ organize_files/type",
          s1["action"] == "organize_files" and s1["params"]["by"] == "type")
    p2 = mock.parse("把桌面文件按月份归档")
    s2 = p2["steps"][0]
    check("Mock 识别『按月份归档桌面』→ organize_files/date",
          s2["action"] == "organize_files" and s2["params"]["by"] == "date")
    p3 = mock.parse("把桌面所有PDF整理到论文资料文件夹")
    check("Mock 对『整理到XX文件夹』仍走 move_files",
          any(st["action"] == "move_files" for st in p3["steps"]))

finally:
    shutil.rmtree(tmp, ignore_errors=True)

print(f"\n失败数: {fail}")
sys.exit(1 if fail else 0)
