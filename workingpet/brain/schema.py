# -*- coding: utf-8 -*-
"""步骤 Schema 定义与合法性校验：规划层输出的 JSON 必须过这一关。"""
import json
from pathlib import Path
from typing import Any, Dict, List

# 当前支持的原子动作
SUPPORTED_ACTIONS = {"create_folder", "move_files", "rename_files",
                     "rename_file", "copy_files", "fill_excel", "generate_document",
                     "write_text_file", "clipboard_set", "launch_app",
                     "organize_files", "find_files", "batch_rename",
                     "compress_files", "extract_archive",
                     "find_duplicates", "cleanup_duplicates", "open_url",
                     "search_papers", "analyze_paper",
                     "lock_screen", "shutdown_timer", "screenshot",
                     "empty_recycle_bin", "open_folder", "create_shortcut",
                     "read_text_file", "read_excel_summary", "copy_to_desktop",
                     "read_clipboard", "web_search",
                     "search_train", "search_hotel",
                     "system_status", "todo_add", "todo_list", "todo_done",
                     "text_stats", "text_polish", "image_resize", "image_convert"}

# 每个动作必填 / 可选参数
ACTION_PARAMS: Dict[str, List[str]] = {
    "create_folder": ["path"],
    "move_files": ["source", "pattern", "dest"],
    "rename_files": ["directory", "rule"],
    "rename_file": ["path", "new_name"],
    "copy_files": ["source", "pattern", "dest"],
    "fill_excel": ["file", "entries"],
    "generate_document": ["source_file", "output_file", "title", "fields"],
    "write_text_file": ["file", "content"],
    "clipboard_set": ["content"],
    "launch_app": ["target"],
    "organize_files": ["directory", "by"],
    "find_files": ["directory"],
    "batch_rename": ["directory", "mode"],
    "compress_files": ["source", "dest"],
    "extract_archive": ["archive", "dest"],
    "find_duplicates": ["directory"],
    "cleanup_duplicates": ["directory"],
    "open_url": ["url"],
    "search_papers": ["keywords"],
    # analyze_paper 至少给 index 或 paper_id，逻辑校验在动作层处理，故这里不强制
    "analyze_paper": [],
    # 系统桌面动作
    "lock_screen": [],
    "shutdown_timer": [],
    "screenshot": ["file"],
    "empty_recycle_bin": [],
    "open_folder": ["path"],
    "create_shortcut": ["target"],
    # 文件 / 办公读取类
    "read_text_file": ["file"],
    "read_excel_summary": ["file"],
    "copy_to_desktop": ["source"],
    "read_clipboard": [],
    # 浏览器信息
    "web_search": ["keywords"],
    # 出行查询辅助（仅查询预填）
    "search_train": ["from_city", "to_city"],
    "search_hotel": ["city"],
    # 系统状态 / 待办 / 文本 / 图片
    "system_status": [],
    "todo_add": ["content"],
    "todo_list": [],
    "todo_done": [],
    "text_stats": [],
    "text_polish": [],
    "image_resize": ["source", "dest"],
    "image_convert": ["source", "dest", "format"],
}


def validate_plan(plan: Any) -> List[str]:
    """校验规划器输出的完整 plan，返回错误列表；空列表 = 合法。

    防御重点：大模型/规则解析可能输出残缺 JSON、未知动作、缺参数，
    必须在进入执行器之前拦截，绝不能让非法步骤到达真实操作层。
    """
    errors: List[str] = []

    if not isinstance(plan, dict):
        return ["规划结果不是 JSON 对象"]

    if not isinstance(plan.get("steps"), list):
        return ["缺少 steps 数组"]

    for i, step in enumerate(plan["steps"], start=1):
        if not isinstance(step, dict):
            errors.append(f"第 {i} 步不是对象")
            continue
        action = step.get("action")
        if action not in SUPPORTED_ACTIONS:
            errors.append(f"第 {i} 步动作 '{action}' 不在支持列表 {sorted(SUPPORTED_ACTIONS)}")
            continue
        params = step.get("params")
        if not isinstance(params, dict):
            errors.append(f"第 {i} 步缺少 params")
            continue
        for need in ACTION_PARAMS[action]:
            if need not in params or not str(params[need]).strip():
                errors.append(f"第 {i} 步动作 {action} 缺少参数 '{need}'")

    return errors


def steps_to_text(steps: List[Dict]) -> str:
    """把步骤序列转成人类可读文本（用于预览/日志）。"""
    lines = []
    for i, s in enumerate(steps, start=1):
        a = s["action"]
        p = s["params"]
        if a == "create_folder":
            lines.append(f"{i}. 创建文件夹：{p['path']}")
        elif a == "move_files":
            lines.append(f"{i}. 移动 {p.get('pattern', '*')} 文件：{p['source']} -> {p['dest']}")
        elif a == "rename_files":
            lines.append(f"{i}. 按规则「{p.get('rule', '')}」重命名 {p['directory']} 下的文件")
        elif a == "rename_file":
            lines.append(f"{i}. 重命名：{p['path']} -> {p.get('new_name', '')}")
        elif a == "copy_files":
            lines.append(f"{i}. 复制 {p.get('pattern', '*')} 文件：{p['source']} -> {p['dest']}")
        elif a == "fill_excel":
            cells = ", ".join(f"{e['address']}={e['value']}" for e in p.get("entries", []))
            lines.append(f"{i}. 在 Excel {p['file']} 填写：{cells}")
        elif a == "generate_document":
            fields = ", ".join(f["label"] for f in p.get("fields", []))
            lines.append(f"{i}. 从 {p['source_file']} 生成文档 {p['output_file']}（字段：{fields}）")
        elif a == "write_text_file":
            lines.append(f"{i}. 写入文本文件：{p['file']}（{len(str(p.get('content','')))} 字符）")
        elif a == "clipboard_set":
            lines.append(f"{i}. 复制到剪贴板：{p.get('content','')}")
        elif a == "launch_app":
            lines.append(f"{i}. 启动应用/打开文件：{p.get('target','')}")
        elif a == "organize_files":
            _mode = "修改月份" if p.get("by", "type") == "date" else "文件类型"
            lines.append(f"{i}. 按{_mode}智能整理文件夹（顶层文件归类到子文件夹）：{p['directory']}")
        elif a == "find_files":
            _kw = p.get("keyword") or p.get("pattern") or "全部"
            _rec = "含子文件夹" if p.get("recursive", True) else "仅顶层"
            lines.append(f"{i}. 查找文件（{_rec}，条件：{_kw}）：{p['directory']}")
        elif a == "batch_rename":
            if p.get("mode") == "sequence":
                lines.append(f"{i}. 统一编号批量改名（前缀 {p.get('prefix','文件')}）：{p['directory']}")
            else:
                lines.append(f"{i}. 文件名查找替换（{p.get('find','')} → {p.get('replace','')}）：{p['directory']}")
        elif a == "compress_files":
            lines.append(f"{i}. 压缩为 zip：{p['source']} -> {p['dest']}")
        elif a == "extract_archive":
            lines.append(f"{i}. 解压压缩包：{p['archive']} -> {p['dest']}")
        elif a == "find_duplicates":
            lines.append(f"{i}. 查重内容重复文件（只读，不删除）：{p['directory']}")
        elif a == "cleanup_duplicates":
            lines.append(f"{i}. 清理重复文件（保留第一份，其余移回收文件夹）：{p['directory']}")
        elif a == "open_url":
            lines.append(f"{i}. 默认浏览器打开：{p.get('url','')}")
        elif a == "search_papers":
            lines.append(f"{i}. 检索论文（数据源 {p.get('source','arxiv')}，最多 {p.get('limit',10)} 条）：{p.get('keywords','')}")
        elif a == "analyze_paper":
            if p.get("index") is not None:
                lines.append(f"{i}. 分析第 {p.get('index')} 篇论文")
            else:
                lines.append(f"{i}. 分析论文：{p.get('paper_id','')}")
        elif a == "lock_screen":
            lines.append(f"{i}. 锁定电脑（锁屏）")
        elif a == "shutdown_timer":
            if str(p.get("action", "shutdown")).lower() == "cancel":
                lines.append(f"{i}. 取消定时关机")
            else:
                lines.append(f"{i}. 设定 {p.get('delay_seconds', 300)} 秒后关机")
        elif a == "screenshot":
            lines.append(f"{i}. 截图保存到：{p.get('file','')}")
        elif a == "empty_recycle_bin":
            lines.append(f"{i}. 清空回收站（不可恢复）")
        elif a == "open_folder":
            lines.append(f"{i}. 打开文件夹：{p.get('path','')}")
        elif a == "create_shortcut":
            lines.append(f"{i}. 创建快捷方式：{p.get('name') or Path(p.get('target','')).stem} -> {p.get('target','')}")
        elif a == "read_text_file":
            lines.append(f"{i}. 读取文本文件：{p.get('file','')}")
        elif a == "read_excel_summary":
            lines.append(f"{i}. 读取表格汇总：{p.get('file','')}")
        elif a == "copy_to_desktop":
            lines.append(f"{i}. 复制文件到桌面：{p.get('source','')}")
        elif a == "read_clipboard":
            lines.append(f"{i}. 读取剪贴板内容")
        elif a == "web_search":
            lines.append(f"{i}. 联网搜索：{p.get('keywords','')}")
        elif a == "search_train":
            _d = f"，{p.get('date','')}出发" if p.get("date") else ""
            lines.append(f"{i}. 打开火车票查询页：{p.get('from_city','')} → {p.get('to_city','')}{_d}（购票手动）")
        elif a == "search_hotel":
            _extra = []
            if p.get("check_in"):
                _extra.append(f"入住 {p['check_in']}")
            if p.get("check_out"):
                _extra.append(f"离店 {p['check_out']}")
            if p.get("keyword"):
                _extra.append(p["keyword"])
            _tail = "（" + "，".join(_extra) + "）" if _extra else ""
            lines.append(f"{i}. 打开酒店查询页：{p.get('city','')}{_tail}（订房手动）")
        elif a == "system_status":
            lines.append(f"{i}. 查看系统状态（CPU/内存/磁盘/进程）")
        elif a == "todo_add":
            _d = f"，截止 {p.get('due')}" if p.get("due") else ""
            lines.append(f"{i}. 添加待办：{p.get('content','')}{_d}")
        elif a == "todo_list":
            lines.append(f"{i}. 列出待办事项")
        elif a == "todo_done":
            lines.append(f"{i}. 完成待办：{p.get('index') or p.get('content') or p.get('id','')}")
        elif a == "text_stats":
            lines.append(f"{i}. 统计文本字数/行数/词数")
        elif a == "text_polish":
            lines.append(f"{i}. 文本{p.get('mode','polish')}处理（摘要/翻译/润色）")
        elif a == "image_resize":
            _s = p.get("scale") or ""
            lines.append(f"{i}. 批量缩放图片 -> {p.get('dest','')}（宽 {p.get('width','')} 高 {p.get('height','')} 比例 {_s}）")
        elif a == "image_convert":
            lines.append(f"{i}. 批量转换图片为 {p.get('format','')} -> {p.get('dest','')}")
        else:
            lines.append(f"{i}. {a} {p}")
    return "\n".join(lines)


def load_plan(json_text: str) -> Dict:
    """安全解析模型返回的 JSON 文本。"""
    try:
        plan = json.loads(json_text)
        if not isinstance(plan, dict):
            return {"task": "", "missing_info": ["解析结果非对象"], "steps": []}
        return plan
    except json.JSONDecodeError:
        return {"task": "", "missing_info": ["模型输出不是合法 JSON"], "steps": []}
