# -*- coding: utf-8 -*-
"""本轮（测试结果整改）修复项的离线回归测试。

覆盖：
1. 文件夹名含“论文”不再被误判成论文检索（走文件移动而非 search_papers）；
2. 主动记忆「记住：…」直接落成长期事实；
3. 多轮追问：缺信息后的补充会与原指令合并重新规划；
4. 资料问答离线时返回本地检索片段（不回退闲聊）；
5. 本地 Ollama 兼容地址允许空 Key，且请求不带鉴权头；远端仍强制校验 Key；
6. 定时任务旧数据缺 id 自动补 id，按索引删除立即落盘。
"""
import json
import sys
import tempfile
import unittest.mock as mock
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import workingpet.core.config as config
import workingpet.execution.actions as act_mod
from workingpet.brain.llm_client import LLMClient
from workingpet.brain.agent import DesktopAgent
from workingpet.memory.store import MemoryStore
from workingpet.brain.router import IntentRouter
import workingpet.storage.knowledge_base as knowledge_base
import workingpet.storage.schedule_store as schedule_store
import workingpet.brain.llm_http as llm_http
def _step(plan, idx=0):
    steps = plan.get("steps") or []
    assert steps, f"没有可执行步骤：{plan}"
    return steps[idx]


def _params(plan, idx=0):
    return _step(plan, idx).get("params", {})


def main():
    tmp = Path(tempfile.mkdtemp())
    config.DATA_DIR = tmp  # 隔离 RAG / 定时任务等数据文件

    # ---------- 1. 论文文件夹名不误判论文检索 ----------
    c = LLMClient(use_mock=True)
    p = c.parse("把桌面所有PDF整理到论文资料文件夹")
    actions = [st["action"] for st in p["steps"]]
    assert "search_papers" not in actions, f"不应触发论文检索：{actions}"
    assert "move_files" in actions, f"应走文件移动：{actions}"

    # 压缩打包（“打成一个 zip”说法）应命中 compress_files，不落移动兜底
    pz = c.parse("把论文资料文件夹打成一个 zip")
    az = [st["action"] for st in pz["steps"]]
    assert az == ["compress_files"], az
    assert "论文资料" in pz["steps"][0]["params"]["source"]

    # 打开文件夹 / 清理重复
    assert [s["action"] for s in c.parse("打开下载文件夹")["steps"]] == ["open_folder"]
    assert [s["action"] for s in c.parse("清理掉重复文件保留第一份")["steps"]] == ["cleanup_duplicates"]

    # ---------- 2. 主动记忆写入 ----------
    r = IntentRouter().classify("记住：我不吃香菜")
    assert r[0] == "memory_remember", r
    assert "香菜" in r[1]["target"], r[1]

    store = MemoryStore(tmp / "agent.db")
    agent = DesktopAgent(llm=LLMClient(use_mock=True), memory=store)
    res = agent.receive("记住：我不吃香菜")
    assert res["type"] == "memory_remember", res
    assert any("香菜" in f["content"] for f in store.list_facts()), \
        store.list_facts()

    # ---------- 3. 追问合并：缺信息 -> 补充 -> 重新规划 ----------
    agent2 = DesktopAgent(llm=LLMClient(use_mock=True),
                          memory=MemoryStore(tmp / "agent2.db"))
    r1 = agent2.receive("在桌面创建一个文件夹")
    assert r1["type"] == "need_info", r1
    assert agent2._pending_need is not None, "应暂存待补全上下文"
    r2 = agent2.receive("新建的文件夹名字是测试文件夹")
    assert r2["type"] == "confirm_required", r2
    assert "测试文件夹" in r2["preview"], r2["preview"]

    # ---------- 4. RAG 离线返回本地片段 ----------
    note = tmp / "笔记.txt"
    note.write_text("桌宠支持本地资料问答，离线时也能检索本地笔记。", encoding="utf-8")
    knowledge_base.build_index(tmp)
    ans = knowledge_base.answer("桌宠怎么问答", llm=None)
    assert "离线模式" in ans, ans
    assert "笔记.txt" in ans, ans

    # ---------- 5. 本地免 Key / 远端强制 Key ----------
    class _FakeResp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return json.dumps({"choices": [{"message": {"content": "ok"}}]}).encode()

    captured = {}

    def _fake_urlopen(req, timeout=20):
        captured["headers"] = dict(req.headers)
        captured["url"] = req.full_url
        return _FakeResp()

    # 本地地址 + 空 Key：放行，且不带 Authorization
    with mock.patch("workingpet.brain.llm_http.urllib.request.urlopen", _fake_urlopen):
        out = llm_http.chat_completions(
            base_url="http://127.0.0.1:11434/v1", api_key="",
            model="qwen3.5:4b", messages=[{"role": "user", "content": "hi"}])
    assert out == "ok", out
    assert "Authorization" not in captured["headers"], captured["headers"]

    # 远端地址 + 空 Key：应报未配置 Key
    try:
        llm_http.chat_completions(
            base_url="https://api.deepseek.com/v1", api_key="",
            model="deepseek-chat", messages=[{"role": "user", "content": "hi"}])
        raise AssertionError("远端空 Key 应抛出 LLMHttpError")
    except llm_http.LLMHttpError as e:
        assert "API Key" in str(e), str(e)

    # ---------- 6. 定时任务：旧数据缺 id 补 id，按索引删除落盘 ----------
    (tmp / "schedule.json").write_text(json.dumps({
        "jobs": [
            {"time": "09:00", "text": "喝水", "last_run_date": ""},
            {"time": "18:00", "text": "下班", "last_run_date": ""},
        ]}, ensure_ascii=False), encoding="utf-8")
    jobs = schedule_store.load()
    assert len(jobs) == 2
    assert all(j.get("id") for j in jobs), "旧数据缺 id 应被补上"
    schedule_store.remove_at(0)
    assert len(schedule_store.load()) == 1, "按索引删除应立即落盘"

    # ================= 第二轮黑盒整改回归 =================
    c2 = LLMClient(use_mock=True)
    AB = str(tmp / "autotest")

    # A09 引号关键词查找 + 地点目录
    p = c2.parse('在下载文件夹查找名字包含"报告"的 Word 文档')
    s = _step(p)
    assert s["action"] == "find_files", s
    assert s["params"]["keyword"] == "报告", s["params"]
    assert s["params"]["directory"].endswith("下载"), s["params"]

    # A12 完整盘符式目录 + 前缀编号
    p = c2.parse(f'把 {AB}\\相册 里的图片统一加前缀"旅行"编号')
    s = _step(p)
    assert s["action"] == "batch_rename" and s["params"]["mode"] == "sequence", s
    assert s["params"]["prefix"] == "旅行", s["params"]
    assert s["params"]["directory"].endswith("相册"), s["params"]

    # A13 单文件改名（新名不带扩展名，由执行层补）
    p = c2.parse(f'把 {AB}\\草稿-记录.txt 重命名为"会议纪要"')
    s = _step(p)
    assert s["action"] == "rename_file", s
    assert s["params"]["new_name"] == "会议纪要", s["params"]

    # A13b 引号源文件名不残留“把/引号”
    p = c2.parse('把"论文草稿.pdf"重命名为"中期检查"')
    prm = _params(p)
    assert prm["path"].endswith("论文草稿.pdf"), prm
    assert "把" not in Path(prm["path"]).name, prm

    # A14/A15 完整目录查重 / 清理
    for text, act in (
        (f"检查 {AB}\\文档 里有没有重复文件", "find_duplicates"),
        (f"清理掉 {AB}\\文档 里的重复文件", "cleanup_duplicates"),
    ):
        s = _step(c2.parse(text))
        assert s["action"] == act, (text, s)
        assert s["params"]["directory"].endswith("文档"), s["params"]

    # A16 多格填写（中文引号、A2/B2 内联赋值）
    p = c2.parse(f'{AB}\\成绩表.xlsx 的 A2 填"张三"，B2 填"计算机学院"')
    prm = _params(p)
    assert _step(p)["action"] == "fill_excel", prm
    entries = {(e["address"]): e["value"] for e in prm["entries"]}
    assert entries == {"A2": "张三", "B2": "计算机学院"}, entries

    # A17 “用某表字段生成文档”，字段从句中提取
    p = c2.parse(f"用 {AB}\\成绩表.xlsx 里的姓名、专业、学号生成一份文档")
    s = _step(p)
    assert s["action"] == "generate_document", s
    labels = [f["label"] for f in s["params"]["fields"]]
    assert labels == ["姓名", "专业", "学号"], labels

    # A18/A19 口语化读取
    assert _step(c2.parse(f"读一下 {AB}\\笔记.txt 写了什么"))["action"] == "read_text_file"
    assert _step(c2.parse(f"看下 {AB}\\成绩表.xlsx 里有哪些数据"))["action"] == "read_excel_summary"

    # A20 冒号后置正文写文本
    p = c2.parse(f"把这段备忘保存到 {AB}\\自动化测试笔记.txt：自动化正文XYZ")
    prm = _params(p)
    assert _step(p)["action"] == "write_text_file", prm
    assert prm["content"] == "自动化正文XYZ", prm

    # A22 剪贴板载荷不包含指令外壳
    p = c2.parse("把这句话抄到剪贴板：自动化测试剪贴板ABC")
    prm = _params(p)
    assert _step(p)["action"] == "clipboard_set", prm
    assert prm["content"] == "自动化测试剪贴板ABC", prm

    # A29 “桌面的X文件夹”所有格目录 + zip 名按源命名
    p = c2.parse("把桌面的论文资料文件夹打成一个 zip")
    prm = _params(p)
    assert _step(p)["action"] == "compress_files", prm
    assert prm["source"].replace("\\", "/").endswith("桌面/论文资料"), prm
    assert "桌面的" not in prm["source"], prm
    assert Path(prm["dest"]).name == "论文资料.zip", prm

    # A42/A43/A44 冒号内联文本处理
    assert _params(c2.parse("统计这句话的字数：一二三四五六七八九十"))["content"] == "一二三四五六七八九十"
    prm = _params(c2.parse("把下面内容翻译成英文：今天天气很好"))
    assert prm["mode"] == "translate" and prm["content"] == "今天天气很好", prm
    prm = _params(c2.parse("润色一下：这个东西很好用"))
    assert prm["mode"] == "polish" and "很好用" in prm["content"], prm

    # A46 图片转换来源目录
    prm = _params(c2.parse(f"把 {AB}\\相册 里的图片转换成 webp"))
    assert _step(c2.parse(f"把 {AB}\\相册 里的图片转换成 webp"))["action"] == "image_convert"
    assert prm["source"].endswith("相册"), prm

    # A47 长定语论文检索不被文件整理语境吞掉，关键词无多余空白
    p = c2.parse("检索关于大模型记忆机制的论文")
    prm = _params(p)
    assert _step(p)["action"] == "search_papers", p
    assert prm["keywords"] == "大模型记忆机制", repr(prm["keywords"])

    # A05 快捷方式解析为程序名 + 中文显示名
    prm = _params(c2.parse("创建一个指向记事本的快捷方式"))
    assert _step(c2.parse("创建一个指向记事本的快捷方式"))["action"] == "create_shortcut"
    assert prm["target"].lower().startswith("notepad"), prm
    assert prm.get("name") == "记事本", prm

    # ---- 多轮槽位合并（agent 层） ----
    ags = DesktopAgent(llm=LLMClient(use_mock=True), memory=MemoryStore(tmp / "s.db"))
    r = ags.receive("帮我在桌面创建一个快捷方式")
    assert r["type"] == "need_info", r
    r = ags.receive("记事本")
    assert r["type"] == "confirm_required", r
    assert "notepad" in r["preview"].lower(), r["preview"]

    agb = DesktopAgent(llm=LLMClient(use_mock=True), memory=MemoryStore(tmp / "b2.db"))
    r = agb.receive("把文件名里的旧名称替换成新名称")
    assert r["type"] == "need_info", r
    r = agb.receive("下载文件夹")
    assert r["type"] == "confirm_required", r
    assert "下载" in r["preview"], r["preview"]

    agc = DesktopAgent(llm=LLMClient(use_mock=True), memory=MemoryStore(tmp / "c2.db"))
    agc.receive("在桌面创建一个文件夹")
    r = agc.receive("算了不弄了")
    assert r["type"] == "task_canceled", r

    # ---- 队列切分 / 近 7 天统计纯函数 ----
    lines = config.split_instruction_lines("第一条\x85第二条\u2028第三条\r\n第四条")
    assert lines == ["第一条", "第二条", "第三条", "第四条"], lines
    stats_empty = config.recent_stats_lines({})
    assert any("近 7 天" in x for x in stats_empty), stats_empty
    stats_one = config.recent_stats_lines(
        {__import__("datetime").date.today().isoformat():
         {"tasks": 2, "ok": 3, "skipped": 0, "failed": 0}})
    assert any("2 个任务" in x for x in stats_one), stats_one

    # ---- 真实执行受影响动作（临时目录，不碰用户文件） ----
    run_dir = tmp / "run"
    run_dir.mkdir(exist_ok=True)

    # 改名自动补扩展名
    src = run_dir / "草稿-记录.txt"
    src.write_text("x", encoding="utf-8")
    rr = act_mod.exec_rename_file({"path": str(src), "new_name": "会议纪要"})
    assert rr["ok"] and (run_dir / "会议纪要.txt").exists(), rr

    # 文本写入 + 读取往返
    tf = run_dir / "笔记.txt"
    wr = act_mod.exec_write_text_file({"file": str(tf), "content": "读取往返内容ABC"})
    assert wr["ok"], wr
    rd = act_mod.exec_read_text_file({"file": str(tf)})
    assert "读取往返内容ABC" in rd.get("content", ""), rd

    # 剪贴板
    cb = act_mod.exec_clipboard_set({"content": "自动化测试剪贴板ABC"})
    assert cb["ok"], cb

    # 图片递归枚举（图片放在子目录）
    album = run_dir / "相册"
    (album / "sub").mkdir(parents=True, exist_ok=True)
    (album / "sub" / "a.jpg").write_bytes(b"not-a-real-image")
    imgs = act_mod._iter_images(str(album))
    assert any(p.name == "a.jpg" for p in imgs), imgs

    # 快捷方式：notepad 解析为真实 exe，中文名保留，url 为 file 协议
    desk = run_dir / "桌面"
    desk.mkdir(exist_ok=True)
    old_places = dict(config.PLACES)
    config.PLACES["桌面"] = desk
    try:
        sc = act_mod.exec_create_shortcut({"target": "notepad.exe", "name": "记事本"})
        assert sc["ok"], sc
        url_files = list(desk.glob("*.url"))
        assert url_files and url_files[0].stem == "记事本", list(desk.glob("*"))
        body = url_files[0].read_text(encoding="utf-8")
        assert "file:///" in body and "notepad" in body.lower(), body
    finally:
        config.PLACES.update(old_places)

    # 截图：不依赖 pyautogui，产物为非空 PNG
    shot = run_dir / "shot.png"
    ss = act_mod.exec_screenshot({"file": str(shot)})
    assert ss["ok"] and shot.is_file() and shot.stat().st_size > 0, ss

    store.close()
    print("[PASS] test_fix_regression：第一轮 + 第二轮（路径/多格填表/文档字段/内联文本/"
          "剪贴板/压缩所属格/编号/查重/快捷方式/槽位合并/队列切分/统计/执行层）全部通过")


if __name__ == "__main__":
    main()
