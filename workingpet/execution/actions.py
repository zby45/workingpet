# -*- coding: utf-8 -*-
"""原子操作库：每个动作 = 执行函数 + 校验函数。

执行函数返回 result dict：
    {"ok": bool, "detail": str, "undo": 回滚数据(列表[(old,new)])}
校验函数接收 (params, result)，返回 (bool, detail)。
所有路径统一用 pathlib，跨平台且处理中文路径安全。
"""
import shutil
import time
from datetime import date
from pathlib import Path
from typing import Dict, List, Tuple


# ================= 执行函数 =================

def exec_create_folder(params: Dict) -> Dict:
    path = Path(params["path"])
    existed = path.is_dir()
    path.mkdir(parents=True, exist_ok=True)
    if existed:
        return {"ok": True, "skipped": True,
                "detail": f"目录已存在，无需重复创建：{path}", "undo": []}
    return {"ok": True, "detail": f"已创建目录 {path}", "undo": []}


def exec_move_files(params: Dict) -> Dict:
    source = Path(params["source"])
    dest = Path(params["dest"])
    # source 是单个文件：移动这一个文件（支持“把某文件移到某文件夹”）
    if source.is_file():
        target = _single_file_target(source, dest)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(source), str(target))
        return {"ok": True, "detail": f"已移动文件 {source} -> {target}",
                "undo": [(str(source), str(target))]}
    pattern = params.get("pattern", "*")
    if not source.is_dir():
        return {"ok": True, "skipped": True,
                "detail": f"源目录不存在，无需移动：{source}", "undo": []}
    dest.mkdir(parents=True, exist_ok=True)
    moved: List[Tuple[str, str]] = []
    for f in sorted(source.glob(pattern)):
        if f.is_file():
            target = _unique_target(dest, f.name)
            shutil.move(str(f), str(target))
            moved.append((str(f), str(target)))
    if not moved:
        return {"ok": True, "skipped": True,
                "detail": f"没有匹配 {pattern} 的文件可移动，跳过", "undo": []}
    return {"ok": True, "detail": f"移动 {len(moved)} 个文件到 {dest}", "undo": moved}


def exec_copy_files(params: Dict) -> Dict:
    source = Path(params["source"])
    dest = Path(params["dest"])
    # source 是单个文件：复制这一个文件（支持“把某文件复制到某文件夹”）
    if source.is_file():
        target = _single_file_target(source, dest)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(str(source), str(target))
        return {"ok": True, "detail": f"已复制文件 {source} -> {target}",
                "undo": [{"kind": "text", "path": str(target), "old": None}]}
    pattern = params.get("pattern", "*")
    if not source.is_dir():
        return {"ok": True, "skipped": True,
                "detail": f"源目录不存在，无需复制：{source}", "undo": []}
    dest.mkdir(parents=True, exist_ok=True)
    copied: List[Tuple[str, str]] = []
    for f in sorted(source.glob(pattern)):
        if f.is_file():
            target = _unique_target(dest, f.name)
            shutil.copy2(str(f), str(target))
            copied.append((str(f), str(target)))
    if not copied:
        return {"ok": True, "skipped": True,
                "detail": f"没有匹配 {pattern} 的文件可复制，跳过", "undo": []}
    # 副本均为新建文件，回滚时删除即可（源文件未动，不能按 move 移回）
    undo = [{"kind": "text", "path": str(t), "old": None} for _, t in copied]
    return {"ok": True, "detail": f"复制 {len(copied)} 个文件到 {dest}", "undo": undo}


def exec_rename_files(params: Dict) -> Dict:
    directory = Path(params["directory"])
    rule = params.get("rule", "日期_原名")
    if not directory.is_dir():
        return {"ok": True, "skipped": True,
                "detail": f"目录不存在，无需重命名：{directory}", "undo": []}
    renamed: List[Tuple[str, str]] = []
    for f in sorted(directory.iterdir()):
        if not f.is_file() or f.name.startswith("."):
            continue
        new_name = _apply_rule(f.name, rule)
        if new_name == f.name:
            continue
        target = _unique_target(directory, new_name)
        f.rename(target)
        renamed.append((str(f), str(target)))
    if not renamed:
        return {"ok": True, "skipped": True,
                "detail": "没有需要重命名的文件（可能已符合命名规则），跳过", "undo": []}
    return {"ok": True, "detail": f"重命名 {len(renamed)} 个文件", "undo": renamed}


def exec_rename_file(params: Dict) -> Dict:
    """把单个文件/文件夹重命名为指定的新名字（只改名，不改变所在目录）。"""
    src = Path(params["path"])
    new_name = str(params["new_name"]).strip()
    if not src.exists():
        return {"ok": True, "skipped": True,
                "detail": f"要重命名的文件不存在，跳过：{src}", "undo": []}
    # 只取文件名部分，禁止借改名携带路径把文件移到别处
    new_name = Path(new_name).name
    if not new_name:
        return {"ok": False, "detail": "新文件名无效", "undo": []}
    # 用户常省略扩展名（如把 草稿.txt 改名为“会议纪要”），自动沿用原扩展名，
    # 否则会生成没有后缀、无法按原程序打开的文件。
    if src.is_file() and src.suffix and not Path(new_name).suffix:
        new_name = f"{new_name}{src.suffix}"
    target = _unique_target(src.parent, new_name)
    if target == src:
        return {"ok": True, "skipped": True,
                "detail": "新旧名字相同，无需重命名", "undo": []}
    src.rename(target)
    return {"ok": True, "detail": f"已重命名 {src.name} -> {target.name}",
            "undo": [(str(src), str(target))]}


def _apply_rule(name: str, rule: str) -> str:
    """按规则生成新文件名；已符合规则则原样返回（保证幂等）。"""
    today = date.today().isoformat()  # 如 2026-09-18
    stem, ext = Path(name).stem, Path(name).suffix
    if rule == "日期_原名":
        return name if stem.startswith(today + "_") else f"{today}_{name}"
    if rule == "原名_日期":
        return name if stem.endswith("_" + today) else f"{stem}_{today}{ext}"
    return name


def _unique_target(directory: Path, name: str) -> Path:
    """目标重名时自动加 (1)(2) 序号，绝不让移动/复制覆盖已有文件。"""
    p = directory / name
    if not p.exists():
        return p
    stem, ext = p.stem, p.suffix
    i = 1
    while True:
        cand = directory / f"{stem}({i}){ext}"
        if not cand.exists():
            return cand
        i += 1


def _single_file_target(source: Path, dest: Path) -> Path:
    """单文件移动/复制的目标路径。

    - dest 是已存在的目录：把文件放进该目录（保持原名，重名加序号）；
    - dest 是已存在的文件：视为完整目标路径，重名加序号；
    - dest 不存在：带扩展名视为完整目标文件，无扩展名视为目标目录（自动创建）；
    - 任何情况下都不覆盖已有文件。
    """
    if dest.is_dir():
        return _unique_target(dest, source.name)
    if dest.exists():
        return _unique_target(dest.parent, dest.name)
    if dest.suffix:
        return dest
    dest.mkdir(parents=True, exist_ok=True)
    return _unique_target(dest, source.name)


# ================= 校验函数 =================

def verify_path_exists(params: Dict, result: Dict) -> Tuple[bool, str]:
    target = Path(params["path"])
    return target.is_dir(), (f"目录存在：{target}" if target.is_dir() else f"目录缺失：{target}")


def verify_moved(params: Dict, result: Dict) -> Tuple[bool, str]:
    undo = result.get("undo") or []
    if not undo:
        return True, "无文件需要移动"
    ok = all(Path(new).exists() for _, new in undo)
    return ok, ("全部目标文件已就位" if ok else "部分目标文件未就位")


def verify_copied(params: Dict, result: Dict) -> Tuple[bool, str]:
    for item in result.get("undo", []):
        path = item["path"] if isinstance(item, dict) else item[1]
        if not Path(path).exists():
            return False, f"复制目标文件不存在：{path}"
    return True, "副本已就位"


def verify_renamed(params: Dict, result: Dict) -> Tuple[bool, str]:
    undo = result.get("undo") or []
    if not undo:
        return True, "无需重命名"
    ok = all(Path(new).exists() for _, new in undo)
    return ok, ("全部新文件名已生效" if ok else "部分重命名未生效")


def verify_rename_file(params: Dict, result: Dict) -> Tuple[bool, str]:
    undo = result.get("undo") or []
    if not undo:
        return True, "无需重命名"
    for old, new in undo:
        if not Path(new).exists():
            return False, f"重命名目标不存在：{new}"
    return True, "重命名已生效"


# ================= MVP-2：Excel 表单填写 =================

def exec_fill_excel(params: Dict) -> Dict:
    """通过 UI 自动化在 WPS 表格中填写单元格。

    params: {
        "file": xlsx 绝对路径,
        "entries": [{"address": "A2", "value": "张三"}, ...]
    }
    执行前用 openpyxl 备份原值（回滚数据），执行后 UI 保存关闭并等待文件释放。
    """
    file_path = Path(params["file"]).resolve()
    entries = params.get("entries") or []
    if not file_path.exists():
        return {"ok": False, "detail": f"文件不存在：{file_path}", "undo": []}
    if not entries:
        return {"ok": False, "detail": "没有要填写的单元格", "undo": []}

    # 备份原始值，作为回滚依据
    original = _read_cells(file_path, [e["address"] for e in entries])

    import os
    import workingpet.execution.desktop_api as desktop_api
    # WP_WPS_ENGINE=ui 强制走模拟点击；COM 异常时自动回退 UI 通道。
    if os.environ.get("WP_WPS_ENGINE", "auto").lower() != "ui":
        try:
            progid = desktop_api.com_fill_excel(str(file_path), entries)
            desktop_api.wait_file_writable(str(file_path))
            filled = ", ".join(f"{e['address']}={e['value']}" for e in entries)
            return {
                "ok": True,
                "detail": f"已通过 WPS 写入并保存：{filled}",
                "undo": original,
                "engine": f"com:{progid}",
            }
        except Exception as com_ex:  # noqa: BLE001
            com_error = str(com_ex)
        else:
            com_error = None
    else:
        com_error = None

    if not desktop_api.open_spreadsheet(str(file_path)):
        detail = f"无法打开 WPS 表格：{file_path}"
        if com_error:
            detail += f"（原生接口失败：{com_error}）"
        return {"ok": False, "detail": detail, "undo": original}

    app, win = desktop_api.connect_spreadsheet(file_path.name)
    if win is None:
        return {"ok": False, "detail": "无法连接 WPS 表格窗口（请确认 WPS 已安装）", "undo": original}

    try:
        desktop_api.focus_editor(win)
        for e in entries:
            desktop_api.fill_cell(win, e["address"], str(e["value"]))
        desktop_api.save_and_close(win)
    except Exception as ex:  # noqa: BLE001
        try:
            desktop_api.save_and_close(win)
        except Exception:  # noqa: BLE001
            pass
        return {"ok": False, "detail": f"填写异常：{ex}", "undo": original}

    # 等待文件句柄释放，否则 openpyxl 读回会 PermissionError
    desktop_api.wait_file_writable(str(file_path))

    filled = ", ".join(f"{e['address']}={e['value']}" for e in entries)
    return {"ok": True, "detail": f"已填写并保存：{filled}", "undo": original}


def verify_fill_excel(params: Dict, result: Dict) -> Tuple[bool, str]:
    """用 openpyxl 读回文件，逐格对比填写值是否生效（不依赖 Excel UI）。"""
    file_path = Path(params["file"]).resolve()
    entries = params.get("entries") or []
    if not file_path.exists():
        return False, f"文件不存在：{file_path}"
    try:
        import openpyxl
        wb = openpyxl.load_workbook(file_path)
        ws = wb.active
        mismatches = []
        for e in entries:
            actual = ws[e["address"]].value
            if str(actual) != str(e["value"]):
                mismatches.append(f"{e['address']} 期望[{e['value']}] 实际[{actual}]")
        wb.close()
        if mismatches:
            return False, "校验未通过：" + "；".join(mismatches)
        return True, f"已确认 {len(entries)} 个单元格填写正确"
    except Exception as ex:  # noqa: BLE001
        return False, f"读回校验失败：{ex}"


def _read_cells(file_path: Path, addresses: List[str]) -> List[Dict]:
    """读取指定单元格的原值（用于回滚）。"""
    try:
        import openpyxl
        wb = openpyxl.load_workbook(file_path)
        ws = wb.active
        cells = [{"address": a, "old_value": ws[a].value} for a in addresses]
        wb.close()
        return cells
    except Exception:  # noqa: BLE001
        return [{"address": a, "old_value": None} for a in addresses]


# ================= MVP-3：WPS 文字文档自动生成 =================

def exec_generate_document(params: Dict) -> Dict:
    """从 Excel 数据读取信息，通过 WPS 文字 UI 自动化生成格式化 docx 文档。

    params: {
        "source_file": xlsx 绝对路径（数据来源）,
        "output_file": docx 绝对路径（生成目标）,
        "title": 文档标题,
        "fields": [{"label": "姓名", "cell": "A2"}, ...]  从 xlsx 读取的字段
    }
    """
    source = Path(params["source_file"]).resolve()
    output = Path(params["output_file"]).resolve()
    title = params.get("title", "个人简介")
    fields = params.get("fields") or []

    if not source.exists():
        return {"ok": False, "detail": f"数据源文件不存在：{source}", "undo": []}

    # 1. 从 Excel 读取字段数据
    try:
        import openpyxl
        wb = openpyxl.load_workbook(source)
        ws = wb.active
        data = {}
        for f in fields:
            data[f["label"]] = ws[f["cell"]].value
        wb.close()
    except Exception as ex:  # noqa: BLE001
        return {"ok": False, "detail": f"读取 Excel 数据失败：{ex}", "undo": []}

    # 2. 准备输出路径（若已存在则备份，用于回滚）
    backup = None
    if output.exists():
        backup = str(output) + ".bak"
        shutil.copy2(str(output), backup)
        output.unlink()

    import os
    import workingpet.execution.desktop_api as desktop_api
    if os.environ.get("WP_WPS_ENGINE", "auto").lower() != "ui":
        try:
            lines = [
                f"{label}：{value if value is not None else ''}"
                for label, value in data.items()
            ]
            progid = desktop_api.com_generate_document(str(output), title, lines)
            desktop_api.wait_file_writable(str(output))
            return {
                "ok": True,
                "detail": f"已生成文档：{output}（含 {len(data)} 个字段，WPS 原生接口）",
                "undo": [{"backup": backup, "output": str(output)}],
                "engine": f"com:{progid}",
            }
        except Exception as com_ex:  # noqa: BLE001
            # 清理可能的半成品，交给下面的 UI 点击通道重建。
            try:
                if output.exists():
                    output.unlink()
            except Exception:  # noqa: BLE001
                pass
            com_error = str(com_ex)
    else:
        com_error = None

    # 3. UI 点击回退通道：准备最小空白 docx，再用 WPS 文字打开并模拟输入。
    _create_blank_docx(output)

    if not desktop_api.open_document(str(output)):
        return {"ok": False, "detail": f"无法打开 WPS 文字：{output}", "undo": [{"backup": backup}]}

    app, win = desktop_api.connect_document(output.name)
    if win is None:
        return {"ok": False, "detail": "无法连接 WPS 文字窗口", "undo": [{"backup": backup}]}

    try:
        # WPS 刚打开时编辑区可能尚未获得焦点，先点击编辑区，避免首次粘贴丢失。
        desktop_api.focus_editor(win)
        # 标题：粘贴后光标仍停在标题段，直接做段落级居中（无需选中或移动光标），
        # 随后回车并留一个空行。标题的加粗/Heading 样式改在文件保存关闭后用
        # python-docx 确定性设置：未选中文本时 Ctrl+B 不会作用于已有标题，
        # Ctrl+Alt+1 等 Alt 组合在部分 WPS 版本还会被 Ribbon 键提示吞掉。
        desktop_api.paste_text(win, title)
        time.sleep(0.3)
        desktop_api.apply_center(win)
        win.type_keys("{ENTER}")
        time.sleep(0.2)
        win.type_keys("{ENTER}")
        time.sleep(0.2)

        # 正文：每个字段一行
        for label, value in data.items():
            line = f"{label}：{value if value is not None else ''}"
            desktop_api.type_paragraph(win, line)

        # 保存关闭
        desktop_api.save_and_close(win)
    except Exception as ex:  # noqa: BLE001
        try:
            desktop_api.save_and_close(win)
        except Exception:  # noqa: BLE001
            pass
        return {"ok": False, "detail": f"文档生成异常：{ex}", "undo": [{"backup": backup}]}

    desktop_api.wait_file_writable(str(output))

    # WPS 关闭、文件句柄释放后，确定性补齐标题样式（Heading1/加粗/字号/中文字体）。
    # WPS 云同步/杀软可能在关窗后短暂占用文件，遇到锁时重试等待。
    polish_note = ""
    polish_err = None
    for _attempt in range(15):
        try:
            _polish_generated_docx(output, title)
            polish_err = None
            break
        except PermissionError as ex:  # noqa: BLE001
            polish_err = ex
            time.sleep(1)
        except Exception as ex:  # noqa: BLE001 美化失败不影响已录入正文
            polish_err = ex
            break
    if polish_err is not None:
        polish_note = f"；标题样式规范化未完成：{polish_err}"

    return {
        "ok": True,
        "detail": f"已生成文档：{output}（含 {len(data)} 个字段）{polish_note}",
        "undo": [{"backup": backup, "output": str(output)}],
    }


def verify_generate_document(params: Dict, result: Dict) -> Tuple[bool, str]:
    """校验生成的 docx：存在、非空，并读回标题与各字段值确认确实写入。"""
    output = Path(params["output_file"]).resolve()
    if not output.exists():
        return False, f"文档未生成：{output}"
    size = output.stat().st_size
    if size < 1000:
        return False, f"文档内容过少（{size} 字节），可能写入失败"

    try:
        import docx
        text = "\n".join(p.text for p in docx.Document(str(output)).paragraphs)
    except Exception:  # noqa: BLE001 读不回文本时不推翻“文件已生成”的结论
        return True, f"文档已生成，大小 {size} 字节（文本读回跳过）"

    missing = []
    title = params.get("title")
    if title and str(title) not in text:
        missing.append(f"标题[{title}]")

    source = params.get("source_file")
    fields = params.get("fields") or []
    if source and fields:
        try:
            import openpyxl
            wb = openpyxl.load_workbook(source)
            ws = wb.active
            for f in fields:
                value = ws[f["cell"]].value
                if value is not None and str(value) not in text:
                    missing.append(f"{f.get('label', '')}值[{value}]")
            wb.close()
        except Exception:  # noqa: BLE001 数据源读失败时仅跳过值比对
            pass

    if missing:
        return False, "文档内容校验未通过，缺少：" + "、".join(missing)
    return True, f"文档已生成并读回校验通过，大小 {size} 字节"


def _create_blank_docx(path: Path) -> None:
    """创建空白 docx。

    优先用 python-docx 生成含完整 styles 的标准包，避免 WPS 打开手工极简包时
    弹“文件修复/受保护”模态而拦截输入；环境缺少 python-docx 时再退回手工
    最小 OOXML 包。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        import docx
        docx.Document().save(str(path))
        return
    except Exception:  # noqa: BLE001
        pass

    import zipfile
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '</Types>'
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        '</Relationships>'
    )
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:body><w:p/></w:body></w:document>'
    )
    with zipfile.ZipFile(str(path), "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", content_types)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", document)


def _polish_generated_docx(path: Path, title: str) -> None:
    """WPS 保存关闭后，把首个非空段落规范为居中加粗的标题样式。

    标题文字与正文已由 WPS 界面真实录入；这里只在落盘文件上补齐格式，
    规避 UI 自动化中“未选中文字时 Ctrl+B 无效 / Alt 样式快捷键被 Ribbon
    拦截 / 光标回移时序不稳”等跨版本问题，且结果可用 python-docx 直接校验。
    """
    import docx
    from docx.shared import Pt, RGBColor
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn

    document = docx.Document(str(path))
    target = None
    for para in document.paragraphs:
        if para.text.strip():
            target = para
            break
    if target is None:
        return

    try:
        target.style = document.styles["Heading 1"]
    except Exception:  # noqa: BLE001 该 WPS 生成的包缺少 Heading 1 样式时退回手动格式
        pass

    target.alignment = WD_ALIGN_PARAGRAPH.CENTER
    for run in target.runs:
        run.bold = True
        if run.font.size is None:
            run.font.size = Pt(18)
        run.font.color.rgb = RGBColor(0, 0, 0)
        run.font.name = "微软雅黑"
        try:
            run._element.rPr.rFonts.set(qn("w:eastAsia"), "微软雅黑")
        except Exception:  # noqa: BLE001
            pass

    document.save(str(path))


# ================= 扩展动作：文本文件 / 剪贴板 / 应用启动 =================

def exec_write_text_file(params: Dict) -> Dict:
    """写入/追加文本文件。params: {file, content, mode("overwrite"|"append")}

    回滚数据：覆盖写入记录原内容；追加写入记录原内容，回滚时整文件恢复原样。
    """
    path = Path(params["file"]).resolve()
    content = str(params.get("content", ""))
    mode = params.get("mode", "overwrite")

    old = None
    if path.exists():
        old = path.read_text(encoding="utf-8", errors="replace")
    path.parent.mkdir(parents=True, exist_ok=True)

    if mode == "append":
        with path.open("a", encoding="utf-8") as f:
            f.write(content)
    else:
        path.write_text(content, encoding="utf-8", newline="")

    return {
        "ok": True,
        "detail": f"已写入文本文件 {path}（{len(content)} 字符）",
        "undo": [{"kind": "text", "path": str(path), "old": old}],
    }


def verify_write_text_file(params: Dict, result: Dict) -> Tuple[bool, str]:
    path = Path(params["file"]).resolve()
    if not path.exists():
        return False, f"文件未生成：{path}"
    return True, f"文件已写入，大小 {path.stat().st_size} 字节"


def exec_clipboard_set(params: Dict) -> Dict:
    """把文本写入系统剪贴板。params: {content}

    回滚数据：记录执行前的剪贴板内容，回滚时恢复。
    """
    import win32clipboard

    old = ""
    try:
        win32clipboard.OpenClipboard()
        try:
            if win32clipboard.IsClipboardFormatAvailable(win32clipboard.CF_UNICODETEXT):
                old = win32clipboard.GetClipboardData(win32clipboard.CF_UNICODETEXT) or ""
        finally:
            win32clipboard.CloseClipboard()
    except Exception:  # noqa: BLE001
        pass

    text = str(params.get("content", ""))
    try:
        win32clipboard.OpenClipboard()
        try:
            win32clipboard.EmptyClipboard()
            win32clipboard.SetClipboardData(win32clipboard.CF_UNICODETEXT, text)
        finally:
            win32clipboard.CloseClipboard()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "detail": f"写入剪贴板失败：{e}", "undo": []}

    return {
        "ok": True,
        "detail": f"已复制到剪贴板：{text}",
        "undo": [{"kind": "clipboard", "old": old}],
    }


def verify_clipboard_set(params: Dict, result: Dict) -> Tuple[bool, str]:
    """读回剪贴板核对（Windows 剪贴板需短暂延时让系统稳定）。"""
    import time
    import win32clipboard

    time.sleep(0.3)
    try:
        win32clipboard.OpenClipboard()
        try:
            if win32clipboard.IsClipboardFormatAvailable(win32clipboard.CF_UNICODETEXT):
                actual = win32clipboard.GetClipboardData(win32clipboard.CF_UNICODETEXT) or ""
            else:
                actual = ""
        finally:
            win32clipboard.CloseClipboard()
    except Exception as e:  # noqa: BLE001
        return False, f"剪贴板读回失败：{e}"
    if str(actual) != str(params.get("content", "")):
        return False, f"剪贴板内容不一致：期望[{params.get('content')}] 实际[{actual}]"
    return True, "剪贴板内容已确认"


# 常见应用中文名/别名 -> Windows 程序名（launch_app 用）
APP_ALIASES = {
    "记事本": "notepad.exe",
    "计算器": "calc.exe",
    "画图": "mspaint.exe",
    "资源管理器": "explorer.exe",
    "我的电脑": "explorer.exe",
    "文件管理器": "explorer.exe",
    "命令提示符": "cmd.exe",
    "cmd": "cmd.exe",
    "powershell": "powershell.exe",
    "浏览器": "explorer.exe",
    "word": "wps.exe",
    "wps文字": "wps.exe",
    "excel": "et.exe",
    "wps表格": "et.exe",
    "ppt": "wpp.exe",
    "wps演示": "wpp.exe",
}


def exec_launch_app(params: Dict) -> Dict:
    """启动程序，或用系统默认方式打开文件/文件夹/网址。params: {target, args?}

    属于单向启动类操作，不产生回滚记录（无法安全撤销已启动的进程）。
    - 可执行文件（.exe/.bat/.cmd/.com）：直接启动，支持 args；
    - 文档/图片/文件夹/.msi 等：用 os.startfile 走系统关联（默认程序），
      不能直接 CreateProcess，否则报 WinError 193「不是有效的 Win32 应用程序」；
    - 中文应用名/命令名：经别名映射后用 shutil.which 解析。
    """
    import os
    import subprocess
    import shutil

    target = str(params["target"]).strip().strip('"')
    args = str(params.get("args") or "").strip()

    # 网址：用默认浏览器打开
    if target.lower().startswith(("http://", "https://")):
        try:
            os.startfile(target)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "detail": f"打开网址失败：{e}", "undo": []}
        return {"ok": True, "detail": f"已在浏览器打开：{target}", "undo": []}

    p = Path(target)
    if p.exists():
        # 文件夹或非可执行文件：走系统关联（默认程序）打开
        if p.is_dir() or p.suffix.lower() not in {".exe", ".bat", ".cmd", ".com"}:
            try:
                os.startfile(str(p))
            except Exception as e:  # noqa: BLE001
                return {"ok": False, "detail": f"打开失败：{e}", "undo": []}
            return {"ok": True, "detail": f"已打开：{p}", "undo": []}
        exe, display = str(p), str(p)
    else:
        # 命令名 / 中文别名：在 PATH 上解析可执行文件
        resolved = APP_ALIASES.get(target, target)
        exe = shutil.which(resolved)
        if exe is None:
            return {"ok": False,
                    "detail": f"无法解析应用「{target}」（未找到 {resolved}），请用完整路径或标准程序名",
                    "undo": []}
        display = resolved

    cmd = [exe] + ([a for a in args.split()] if args else [])
    try:
        subprocess.Popen(cmd)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "detail": f"启动失败：{e}", "undo": []}
    return {"ok": True, "detail": f"已启动：{display}", "undo": []}


def verify_launch_app(params: Dict, result: Dict) -> Tuple[bool, str]:
    """启动动作本身成功即通过；无法可靠验证进程生命周期。"""
    return result.get("ok", False), result.get("detail", "启动状态未知")



# ================= 扩展动作：文件夹智能整理 =================

# 扩展名 -> 分类子文件夹（按类型整理时使用）
TYPE_BUCKETS = {
    "图片": {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".svg", ".heic"},
    "文档": {".pdf", ".doc", ".docx", ".txt", ".md", ".rtf", ".wps", ".epub"},
    "表格": {".xls", ".xlsx", ".csv", ".et"},
    "演示": {".ppt", ".pptx", ".wpp", ".key"},
    "压缩包": {".zip", ".rar", ".7z", ".tar", ".gz", ".bz2"},
    "安装包": {".exe", ".msi", ".apk", ".dmg"},
    "视频": {".mp4", ".mkv", ".avi", ".mov", ".flv", ".wmv", ".webm", ".m4v", ".ts"},
    "音频": {".mp3", ".wav", ".flac", ".aac", ".ogg", ".m4a", ".wma"},
    "代码": {".py", ".js", ".java", ".c", ".cpp", ".h", ".html", ".css",
             ".json", ".xml", ".sql", ".go", ".rs", ".sh"},
}
# 未下载完 / 临时文件不整理，避免移动正在写入的文件
_SKIP_EXT = {".tmp", ".crdownload", ".part", ".download", ".td", ".!ut"}


def _bucket_for(ext: str) -> str:
    ext = ext.lower()
    for cat, exts in TYPE_BUCKETS.items():
        if ext in exts:
            return cat
    return "其他"


def exec_organize_files(params: Dict) -> Dict:
    """把一个文件夹【顶层】散落的文件按类型或修改月份归类到子文件夹。

    params: {
        "directory": 要整理的目录绝对路径,
        "by": "type"（默认，按文件类型）或 "date"（按修改月份 YYYY-MM）
    }
    只动顶层文件、不递归、不碰已有子文件夹与临时文件；重复执行幂等。
    回滚：把文件逆序移回原位，并删除本次新建、回滚后为空的分类目录。
    """
    import datetime

    directory = Path(params["directory"]).resolve()
    by = str(params.get("by") or "type").strip().lower()
    if by not in ("type", "date"):
        by = "type"
    if not directory.is_dir():
        return {"ok": True, "skipped": True,
                "detail": f"目录不存在，无需整理：{directory}", "undo": []}

    moved: List[Tuple[str, str]] = []
    made_dirs: List[str] = []
    for f in sorted(directory.iterdir()):
        if not f.is_file() or f.name.startswith("."):
            continue  # 不递归、不动子文件夹、不碰隐藏文件
        if f.suffix.lower() in _SKIP_EXT:
            continue  # 跳过未下载完 / 临时文件
        if by == "date":
            sub = datetime.datetime.fromtimestamp(
                f.stat().st_mtime).strftime("%Y-%m")
        else:
            sub = _bucket_for(f.suffix)
        target_dir = directory / sub
        if not target_dir.exists():
            target_dir.mkdir(parents=True, exist_ok=True)
            made_dirs.append(str(target_dir))
        target = _unique_target(target_dir, f.name)
        shutil.move(str(f), str(target))
        moved.append((str(f), str(target)))

    if not moved:
        return {"ok": True, "skipped": True,
                "detail": "文件夹已经很整齐，没有需要归类的文件，跳过", "undo": []}
    # rmdir 记录放在移动记录之前：逆序回滚时先把文件移回（目录变空），最后才删空目录
    undo = [{"kind": "rmdir", "path": d} for d in made_dirs] + moved
    mode_cn = "修改月份" if by == "date" else "文件类型"
    return {"ok": True,
            "detail": f"已按{mode_cn}整理 {directory} 中的 {len(moved)} 个文件",
            "undo": undo}


def verify_organize_files(params: Dict, result: Dict) -> Tuple[bool, str]:
    moves = [u for u in (result.get("undo") or []) if not isinstance(u, dict)]
    if not moves:
        return True, "没有需要整理的文件"
    ok = all(Path(new).exists() for _, new in moves)
    return ok, ("文件已全部归类到子文件夹" if ok else "部分文件未归类成功")



# ================= 扩展动作：查找文件（只读，零副作用） =================

def exec_find_files(params: Dict) -> Dict:
    """在目录中查找文件，只读取、不修改任何东西。

    params: {
        "directory": 查找目录绝对路径,
        "pattern":  可选，通配符（如 *.pdf），默认 *,
        "keyword":  可选，文件名需包含的关键词（大小写不敏感）,
        "recursive":可选，是否递归子文件夹，默认 true
    }
    """
    directory = Path(params["directory"]).resolve()
    pattern = str(params.get("pattern") or "*").strip() or "*"
    keyword = str(params.get("keyword") or "").strip().lower()
    recursive = bool(params.get("recursive", True))
    if not directory.is_dir():
        return {"ok": True, "detail": f"目录不存在，跳过：{directory}",
                "undo": [], "found": []}

    iterator = directory.rglob(pattern) if recursive else directory.glob(pattern)
    found = [str(f) for f in sorted(iterator)
             if f.is_file() and not f.name.startswith(".")
             and (not keyword or keyword in f.name.lower())]

    if not found:
        detail = f"在 {directory} 没有找到匹配的文件"
    else:
        shown = found[:20]
        more = f"\n……等共 {len(found)} 个" if len(found) > 20 else ""
        detail = f"在 {directory} 找到 {len(found)} 个匹配文件：\n" + "\n".join(shown) + more
    return {"ok": True, "detail": detail, "undo": [], "found": found}


def verify_find_files(params: Dict, result: Dict) -> Tuple[bool, str]:
    missing = [p for p in (result.get("found") or []) if not Path(p).exists()]
    if missing:
        return False, f"{len(missing)} 个查找结果已失效"
    return True, f"找到 {len(result.get('found') or [])} 个文件，路径均有效"


# ================= 扩展动作：批量改名增强 =================

def exec_batch_rename(params: Dict) -> Dict:
    """对目录【顶层】匹配文件批量改名，可完整回滚（记录 old/new）。

    两种模式：
    - replace：把文件名主体中的 find 文字替换为 replace（保留扩展名）；
    - sequence：统一为 prefix + 两位序号（保留原扩展名），如 旅行01.jpg。
    params: {directory, mode("replace"|"sequence"), pattern?(默认*),
             find, replace / prefix, start?, digits?}
    """
    directory = Path(params["directory"]).resolve()
    mode = str(params.get("mode") or "replace").strip()
    pattern = str(params.get("pattern") or "*").strip() or "*"
    if not directory.is_dir():
        return {"ok": True, "skipped": True,
                "detail": f"目录不存在，无需改名：{directory}", "undo": []}

    files = sorted(f for f in directory.glob(pattern)
                   if f.is_file() and not f.name.startswith("."))
    renamed: List[Tuple[str, str]] = []

    if mode == "sequence":
        prefix = str(params.get("prefix") or "文件")
        try:
            start = int(params.get("start") or 1)
            digits = max(1, int(params.get("digits") or 2))
        except (TypeError, ValueError):
            start, digits = 1, 2
        for idx, f in enumerate(files, start=start):
            new_name = f"{prefix}{str(idx).zfill(digits)}{f.suffix}"
            if new_name == f.name:
                continue
            target = _unique_target(directory, new_name)
            f.rename(target)
            renamed.append((str(f), str(target)))
        detail = f"已按序号批量改名 {len(renamed)} 个文件（前缀「{prefix}」）"
    else:
        find = str(params.get("find") or "")
        repl = str(params.get("replace") or "")
        if not find:
            return {"ok": False, "detail": "替换模式缺少要查找的文字 find", "undo": []}
        for f in files:
            if find not in f.stem:
                continue
            new_name = f.stem.replace(find, repl) + f.suffix
            if new_name == f.name:
                continue
            target = _unique_target(directory, new_name)
            f.rename(target)
            renamed.append((str(f), str(target)))
        detail = f"已把文件名中的「{find}」替换为「{repl}」，共改名 {len(renamed)} 个"

    if not renamed:
        return {"ok": True, "skipped": True,
                "detail": "没有符合改名条件的文件（可能已是目标名称），跳过", "undo": []}
    return {"ok": True, "detail": detail, "undo": renamed}



# ================= 扩展动作：压缩 / 解压（防 zip-slip） =================

def exec_compress_files(params: Dict) -> Dict:
    """把文件或文件夹打成 zip。params: {source(文件/目录), dest(输出.zip)}
    回滚：删除生成的 zip（复用 text kind 且 old=None -> 回滚时 unlink）。
    """
    source = Path(params["source"])
    dest = Path(params["dest"])
    if not source.exists():
        return {"ok": True, "skipped": True,
                "detail": f"要压缩的对象不存在，跳过：{source}", "undo": []}
    if dest.suffix.lower() != ".zip":
        dest = dest.with_suffix(".zip")
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        dest.unlink()  # 重建，保证回滚可干净删除
    base = str(dest.with_suffix(""))
    shutil.make_archive(base, "zip", root_dir=str(source.parent),
                        base_dir=source.name)
    out = Path(base + ".zip")
    size = out.stat().st_size if out.exists() else 0
    return {"ok": True, "detail": f"已压缩为 {out}（{size} 字节）",
            "undo": [{"kind": "text", "path": str(out), "old": None}]}


def verify_compress_files(params: Dict, result: Dict) -> Tuple[bool, str]:
    dest = Path(params["dest"])
    if dest.suffix.lower() != ".zip":
        dest = dest.with_suffix(".zip")
    return dest.is_file(), (f"压缩包已生成：{dest}" if dest.is_file()
                            else f"压缩包未生成：{dest}")


def exec_extract_archive(params: Dict) -> Dict:
    """解压 zip 到目录，防 zip-slip：每个条目解出路径必须落在目标目录内。
    params: {archive(.zip), dest(目标目录)}
    回滚：删除本次解压出的每个文件（text kind old=None -> unlink）。
    """
    import zipfile
    archive = Path(params["archive"])
    dest = Path(params["dest"])
    if not archive.is_file():
        return {"ok": False, "detail": f"压缩包不存在：{archive}", "undo": []}
    dest.mkdir(parents=True, exist_ok=True)
    dest_resolved = str(dest.resolve())
    extracted: List[str] = []

    def _undo():
        return [{"kind": "text", "path": pp, "old": None} for pp in extracted]

    try:
        with zipfile.ZipFile(str(archive)) as z:
            for info in z.infolist():
                target = (dest / info.filename).resolve()
                if not str(target).startswith(dest_resolved):
                    return {"ok": False,
                            "detail": f"压缩包含逃逸路径，已拒绝解出：{info.filename}",
                            "undo": _undo()}
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with z.open(info) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                extracted.append(str(target))
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "detail": f"解压失败：{e}", "undo": _undo()}
    if not extracted:
        return {"ok": True, "skipped": True,
                "detail": "压缩包内没有可解压的文件", "undo": []}
    return {"ok": True, "detail": f"已解压 {len(extracted)} 个文件到 {dest}",
            "undo": _undo()}


def verify_extract_archive(params: Dict, result: Dict) -> Tuple[bool, str]:
    dest = Path(params["dest"])
    return dest.is_dir(), (f"已解压到目录：{dest}" if dest.is_dir()
                          else f"解压目录缺失：{dest}")


# ================= 扩展动作：文件查重（只读，零副作用） =================

def _sha1_of_file(path: Path, chunk: int = 1 << 16) -> str:
    import hashlib
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for blk in iter(lambda: f.read(chunk), b""):
            h.update(blk)
    return h.hexdigest()


def exec_find_duplicates(params: Dict) -> Dict:
    """按内容查找重复文件：先按大小分组，再对同大小文件算 SHA-1。只读。

    params: {directory, recursive(默认 true)}
    返回 duplicates: [[相同文件路径...], ...]；只报告、绝不自动删除。
    """
    directory = Path(params["directory"]).resolve()
    recursive = bool(params.get("recursive", True))
    if not directory.is_dir():
        return {"ok": True, "skipped": True,
                "detail": f"目录不存在：{directory}", "undo": [], "duplicates": []}
    it = directory.rglob("*") if recursive else directory.glob("*")
    by_size: Dict[int, List[str]] = {}
    for f in it:
        if f.is_file() and not f.name.startswith("."):
            try:
                by_size.setdefault(f.stat().st_size, []).append(str(f))
            except OSError:
                pass
    groups: List[List[str]] = []
    for paths in by_size.values():
        if len(paths) < 2:
            continue
        by_hash: Dict[str, List[str]] = {}
        for pp in paths:
            try:
                by_hash.setdefault(_sha1_of_file(Path(pp)), []).append(pp)
            except OSError:
                pass
        for ps in by_hash.values():
            if len(ps) > 1:
                groups.append(ps)
    if not groups:
        detail = f"在 {directory} 没有发现内容重复的文件"
    else:
        total = sum(len(g) - 1 for g in groups)
        lines = [f"发现 {len(groups)} 组重复、共 {total} 个冗余文件（已列出，不会自动删除）："]
        for g in groups[:10]:
            lines.append("  " + " = ".join(Path(pp).name for pp in g))
        detail = "\n".join(lines)
    return {"ok": True, "detail": detail, "undo": [], "duplicates": groups}


def verify_find_duplicates(params: Dict, result: Dict) -> Tuple[bool, str]:
    return True, "查重为只读操作，已完成"


def _dup_groups_of(directory: Path, recursive: bool):
    """返回按内容(SHA-1)确认重复的文件组，每组已按路径排序。"""
    it = directory.rglob("*") if recursive else directory.glob("*")
    by_size = {}
    for f in it:
        if f.is_file() and not f.name.startswith("."):
            try:
                by_size.setdefault(f.stat().st_size, []).append(str(f))
            except OSError:
                pass
    groups = []
    for paths in by_size.values():
        if len(paths) < 2:
            continue
        by_hash = {}
        for pp in paths:
            try:
                by_hash.setdefault(_sha1_of_file(Path(pp)), []).append(pp)
            except OSError:
                pass
        for ps in by_hash.values():
            if len(ps) > 1:
                groups.append(sorted(ps))
    return groups


def exec_cleanup_duplicates(params: Dict) -> Dict:
    """按组保留第一份，其余重复文件移到同目录下的回收文件夹（可回滚），不永久删除。

    params: {directory, recursive(默认 true)}
    """
    import shutil, time
    directory = Path(params["directory"]).resolve()
    recursive = bool(params.get("recursive", True))
    if not directory.is_dir():
        return {"ok": True, "skipped": True,
                "detail": f"目录不存在：{directory}", "undo": []}
    groups = _dup_groups_of(directory, recursive)
    if not groups:
        return {"ok": True, "skipped": True,
                "detail": "没有重复文件需要清理", "undo": []}
    recycle = directory / ("_重复文件回收_" + time.strftime("%H%M%S"))
    recycle.mkdir(parents=True, exist_ok=True)
    moved = []
    freed = 0
    for g in groups:
        for extra in g[1:]:
            src = Path(extra)
            target = recycle / src.name
            n = 1
            while target.exists():
                target = recycle / (src.stem + "_" + str(n) + src.suffix)
                n += 1
            try:
                freed += src.stat().st_size
                shutil.move(str(src), str(target))
                moved.append((str(src), str(target)))
            except OSError:
                pass
    if not moved:
        try:
            recycle.rmdir()
        except OSError:
            pass
        return {"ok": True, "skipped": True,
                "detail": "重复文件无法移动（可能被占用）", "undo": []}
    # rmdir 放最前：逆序回滚时先把文件移回原路径，再删空回收文件夹
    undo = [{"kind": "rmdir", "path": str(recycle)}] + moved
    mb = freed / (1024 * 1024)
    detail = "已清理 %d 个重复文件，约释放 %.1f MB（移入回收文件夹，可撤销）" % (len(moved), mb)
    return {"ok": True, "detail": detail, "undo": undo}


def verify_cleanup_duplicates(params: Dict, result: Dict) -> Tuple[bool, str]:
    moves = [u for u in (result.get("undo") or []) if not isinstance(u, dict)]
    if not moves:
        return True, "没有移动文件"
    ok = all(Path(new).exists() for _, new in moves)
    return ok, "回收文件夹内文件已就位" if ok else "部分文件未在回收文件夹"


# ================= 扩展动作：打开网址（单向） =================

def exec_open_url(params: Dict) -> Dict:
    """用系统默认浏览器打开网址/搜索词。params: {url} 单向，不回滚。"""
    import webbrowser
    url = str(params.get("url", "")).strip()
    if not url:
        return {"ok": False, "detail": "缺少要打开的网址", "undo": []}
    if not (url.startswith("http://") or url.startswith("https://")):
        url = "https://" + url
    try:
        webbrowser.open(url)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "detail": f"打开浏览器失败：{e}", "undo": []}
    return {"ok": True, "detail": f"已在默认浏览器打开：{url}", "undo": []}


def verify_open_url(params: Dict, result: Dict) -> Tuple[bool, str]:
    return result.get("ok", False), result.get("detail", "打开状态未知")


# ================= 联网动作：论文检索与分析 =================

PAPER_ANALYSIS_SYSTEM = """你是资深学术导师，擅长为研究生精读和拆解论文。
请根据用户提供的论文标题、摘要和元信息，输出一份结构清晰、有深度的中文分析报告。
严格使用以下八个小节（用中文小标题），信息不足的小节如实说明，不要编造论文中没有的数据或结论：
一、论文概况：标题、作者、年份、出处、研究领域
二、研究问题与背景：要解决什么问题、为什么重要
三、核心方法与技术路线：关键思路、模型/算法/流程
四、主要创新点：相对已有工作的新贡献
五、数据与实验设置：数据集、指标、实验方式（摘要未提则说明）
六、关键结论：主要发现与结果
七、局限性与可质疑之处
八、启示与可借鉴之处：对读者自身研究的具体建议
语言专业但易懂，每节用要点或简短段落，避免空话。"""


def exec_search_papers(params: Dict) -> Dict:
    """按关键词检索学术论文，返回候选列表并保存到会话。无本地副作用、不回滚。"""
    import workingpet.integrations.paper_sources as paper_sources
    from workingpet.integrations.paper_session import session

    keywords = params.get("keywords", "")
    source = params.get("source", "arxiv") or "arxiv"
    limit = params.get("limit", 10)
    year = params.get("year")
    try:
        papers = paper_sources.search_papers(
            keywords, source=source, limit=limit, year=year)
    except paper_sources.PaperSearchError as e:
        return {"ok": False, "detail": str(e), "undo": []}
    kw_text = keywords if isinstance(keywords, str) else " ".join(map(str, keywords))
    session.save(papers, keywords=kw_text, source=source)
    return {"ok": True, "undo": [], "papers": papers,
            "detail": paper_sources.format_paper_list(papers)}


def verify_search_papers(params: Dict, result: Dict) -> Tuple[bool, str]:
    papers = result.get("papers")
    if not isinstance(papers, list):
        return False, "检索结果格式不正确"
    if papers and not all(p.get("title") for p in papers):
        return False, "部分论文缺少标题"
    return True, f"已检索到 {len(papers)} 篇候选论文"


def _locate_target_paper(params: Dict):
    """从会话中按序号/ID 定位待分析论文；会话为空时尝试从磁盘恢复。"""
    from workingpet.integrations.paper_session import session

    if session.count == 0:
        session.restore()
    paper = None
    if params.get("index") is not None:
        paper = session.get_by_index(params["index"])
    if paper is None and params.get("paper_id"):
        paper = session.get_by_id(params["paper_id"])
    return paper


def _paper_brief(paper: Dict, focus: str = "") -> str:
    authors = "、".join(paper.get("authors", [])[:5])
    lines = [
        f"论文标题：{paper.get('title', '')}",
        f"作者：{authors or '作者信息缺失'}",
        f"年份：{paper.get('year', '')}    出处：{paper.get('venue', '')}",
        f"摘要：{paper.get('abstract', '') or '（该数据源未提供摘要）'}",
        f"原文链接：{paper.get('url', '')}",
    ]
    if focus:
        lines.append(f"请在分析中额外重点关注：{focus}")
    return "\n".join(lines)


def _offline_paper_analysis(paper: Dict) -> str:
    """离线模式：基于摘要的模板化分析，明确标注深度有限。"""
    abstract = paper.get("abstract", "") or "（该论文未提供摘要，无法深入分析）"
    authors = "、".join(paper.get("authors", [])[:5]) or "作者信息缺失"
    return f"""（离线模式：当前未配置可用大模型，以下基于论文摘要整理，深度有限）
一、论文概况
标题：{paper.get('title', '')}
作者：{authors}
年份：{paper.get('year', '')}；出处：{paper.get('venue', '')}
二、研究问题与背景
{abstract}
三、核心方法与技术路线
摘要未提供足够细节，需阅读原文进一步确认。
四、主要创新点
需结合全文与相关工作对比判断。
五、数据与实验设置
摘要未明确，需查阅原文。
六、关键结论
需结合全文确认。
七、局限性与可质疑之处
离线模式无法评估，建议结合原文实验部分判断。
八、启示与可借鉴之处
配置有效大模型后可获得完整分析，或直接打开原文链接精读：
{paper.get('url', '')}"""


def exec_analyze_paper(params: Dict) -> Dict:
    """对选中论文做结构化深度分析。无本地副作用、不回滚。"""
    from workingpet.brain.llm_client import LLMClient

    paper = _locate_target_paper(params)
    if paper is None:
        return {"ok": True, "skipped": True, "undo": [],
                "detail": "还没有可分析的论文或序号无效。请先检索论文，再回复「分析第 N 篇」。"}
    focus = str(params.get("focus", "")).strip()
    llm = LLMClient()
    report = ""
    if not llm.use_mock:
        report = llm.chat(_paper_brief(paper, focus),
                          system=PAPER_ANALYSIS_SYSTEM).strip()
        if report.startswith("对话服务暂不可用") or report.startswith("（离线模式）"):
            report = ""  # 服务异常时降级为离线模板
    if not report:
        report = _offline_paper_analysis(paper)
    return {"ok": True, "undo": [], "analysis": report,
            "paper_title": paper.get("title", ""), "detail": report}


def verify_analyze_paper(params: Dict, result: Dict) -> Tuple[bool, str]:
    report = result.get("analysis") or result.get("detail", "")
    if len(report) < 50:
        return False, "分析报告内容过短，可能生成失败"
    return True, "论文分析报告已生成"


# ================= 系统 / 信息 / 读取类扩展动作 =================

def _verify_launch_like(params: Dict, result: Dict) -> Tuple[bool, str]:
    """单向启动/系统类动作：执行成功即通过，无法可靠校验进程生命周期。"""
    return result.get("ok", False), result.get("detail", "状态未知")


# ---------- 系统桌面动作 ----------

def exec_lock_screen(params: Dict) -> Dict:
    """锁定工作站（锁屏）。单向操作，不产生回滚记录。"""
    import ctypes
    try:
        ctypes.windll.user32.LockWorkStation()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "detail": f"锁屏失败：{e}", "undo": []}
    return {"ok": True, "detail": "已锁定工作站", "undo": []}


def exec_shutdown_timer(params: Dict) -> Dict:
    """定时关机 / 取消定时关机。

    params:
        action: "shutdown"（默认）或 "cancel"
        delay_seconds: 关机倒计时秒数，默认 300，下限 60（防误触）
    单向系统操作，不回滚；cancel 用于撤销已设定的定时关机。
    """
    import subprocess

    action = str(params.get("action", "shutdown")).strip().lower()
    if action == "cancel":
        try:
            subprocess.run(["shutdown", "/a"], capture_output=True,
                           text=True, timeout=10)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "detail": f"取消定时关机失败：{e}", "undo": []}
        return {"ok": True, "detail": "已取消预定的定时关机", "undo": []}

    try:
        delay = int(params.get("delay_seconds", 300))
    except (TypeError, ValueError):
        delay = 300
    delay = max(60, delay)  # 最短 60 秒，留出取消窗口
    try:
        subprocess.run(["shutdown", "/s", "/t", str(delay)],
                       capture_output=True, text=True, timeout=10)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "detail": f"设置定时关机失败：{e}", "undo": []}
    return {"ok": True,
            "detail": f"已设定 {delay} 秒后关机（如需撤销，用取消定时关机）",
            "undo": []}


def _grab_screen_image():
    """抓取整屏，返回 PIL.Image。优先 Pillow，其次 Win32 GDI，避免强依赖 pyautogui。"""
    # 1) Pillow ImageGrab（项目已依赖 Pillow，打包 hook 完整）
    try:
        from PIL import ImageGrab
        return ImageGrab.grab(all_screens=True)
    except Exception:  # noqa: BLE001
        pass
    # 2) pyautogui（若测试/用户环境恰好安装）
    try:
        import pyautogui  # type: ignore
        return pyautogui.screenshot()
    except Exception:  # noqa: BLE001
        pass
    # 3) 纯 ctypes + GDI 兜底
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32
    width, height = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
    hwnd_dc = user32.GetDC(0)
    mem_dc = gdi32.CreateCompatibleDC(hwnd_dc)
    bmp = gdi32.CreateCompatibleBitmap(hwnd_dc, width, height)
    gdi32.SelectObject(mem_dc, bmp)
    gdi32.BitBlt(mem_dc, 0, 0, width, height, hwnd_dc, 0, 0, 0x00CC0020)
    try:
        from PIL import Image
        bmi = ctypes.create_string_buffer(40)
        ctypes.cast(bmi, ctypes.POINTER(wintypes.DWORD))[0] = 40
        ctypes.cast(ctypes.addressof(bmi) + 4,
                    ctypes.POINTER(wintypes.LONG))[0] = width
        ctypes.cast(ctypes.addressof(bmi) + 8,
                    ctypes.POINTER(wintypes.LONG))[0] = -height
        ctypes.cast(ctypes.addressof(bmi) + 12,
                    ctypes.POINTER(wintypes.WORD))[0] = 1
        ctypes.cast(ctypes.addressof(bmi) + 14,
                    ctypes.POINTER(wintypes.WORD))[0] = 32
        buf = ctypes.create_string_buffer(width * height * 4)
        gdi32.GetDIBits(mem_dc, bmp, 0, height, buf, bmi, 0)
        return Image.frombuffer("RGB", (width, height), buf, "raw", "BGRX", 0, 1)
    finally:
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mem_dc)
        user32.ReleaseDC(0, hwnd_dc)


def exec_screenshot(params: Dict) -> Dict:
    """截取当前屏幕并保存为 PNG。新生成的图片可回滚删除。"""
    f = Path(params["file"])
    f.parent.mkdir(parents=True, exist_ok=True)
    try:
        img = _grab_screen_image()
        img.save(str(f))
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "detail": f"截图失败：{e}", "undo": []}
    return {"ok": True, "detail": f"已保存屏幕截图：{f}",
            "undo": [{"kind": "text", "path": str(f), "old": None}]}


def verify_screenshot(params: Dict, result: Dict) -> Tuple[bool, str]:
    f = Path(params.get("file", ""))
    if not f.is_file() or f.stat().st_size == 0:
        return False, "截图文件未生成或为空"
    return True, "截图已保存"


def exec_empty_recycle_bin(params: Dict) -> Dict:
    """清空回收站。不可逆操作，不提供回滚。"""
    import ctypes
    # SHERB_NOCONFIRMATION | NOPROGRESSUI | NOSOUND = 0x7
    try:
        ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 0x7)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "detail": f"清空回收站失败：{e}", "undo": []}
    return {"ok": True, "detail": "已清空回收站（清空后不可恢复）", "undo": []}


def exec_open_folder(params: Dict) -> Dict:
    """用资源管理器打开指定文件夹。单向操作。"""
    import os

    p = Path(params["path"])
    if not p.is_dir():
        return {"ok": True, "skipped": True,
                "detail": f"文件夹不存在，跳过：{p}", "undo": []}
    try:
        os.startfile(str(p))
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "detail": f"打开文件夹失败：{e}", "undo": []}
    return {"ok": True, "detail": f"已打开文件夹：{p}", "undo": []}


def _resolve_program_path(target: str):
    """把中文别名 / 命令名（记事本、notepad.exe）解析为真实 exe 路径；找不到返回 None。"""
    import os
    import shutil

    p = Path(target)
    if p.is_file():
        return p.resolve()
    candidates = []
    alias = APP_ALIASES.get(target) or APP_ALIASES.get(target.lower())
    if alias:
        candidates.append(alias)
    raw = target.strip()
    candidates.extend([raw, raw + ".exe", Path(raw).name])
    for cand in candidates:
        found = shutil.which(cand)
        if found:
            return Path(found).resolve()
    # 常见系统目录兜底（PATH 被裁剪时）
    sysroot = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    for cand in candidates:
        for sub in ("System32", ""):
            exe = sysroot / sub / cand
            if exe.is_file():
                return exe
    return None


def exec_create_shortcut(params: Dict) -> Dict:
    """在演示桌面创建 .url 快捷方式（指向程序/文件/网址）。

    params: target（程序/文件绝对路径、命令别名或网址）、name（可选，快捷方式名）。
    新建的快捷方式可回滚删除。
    """
    import workingpet.core.config as config
    target = str(params.get("target", "")).strip().strip('"')
    if not target:
        return {"ok": False, "detail": "缺少快捷方式目标", "undo": []}
    name = str(params.get("name") or "").strip()
    if not name:
        # 目标是中文别名时直接用中文名，避免生成 notepad 之类的英文名
        name = target if target in APP_ALIASES else (Path(target).stem or "快捷方式")

    if target.lower().startswith(("http://", "https://")):
        url = target
    elif Path(target).exists():
        url = Path(target).resolve().as_uri()
    else:
        exe = _resolve_program_path(target)
        if exe is not None:
            url = exe.as_uri()
        else:
            url = target  # 实在解析不了才保留命令名兜底

    safe = "".join(c for c in name if c not in '\\/:*?"<>|').strip() or "快捷方式"
    desktop = config.PLACES["桌面"]
    desktop.mkdir(parents=True, exist_ok=True)
    link = _unique_target(desktop, f"{safe}.url")
    link.write_text(f"[InternetShortcut]\nURL={url}\n", encoding="utf-8")
    return {"ok": True, "detail": f"已创建快捷方式：{link.name} -> {target}",
            "undo": [{"kind": "text", "path": str(link), "old": None}]}


def verify_create_shortcut(params: Dict, result: Dict) -> Tuple[bool, str]:
    if not result.get("ok"):
        return False, result.get("detail", "快捷方式创建失败")
    return True, "快捷方式已创建"


# ---------- 文件 / 办公读取类 ----------

def exec_read_text_file(params: Dict) -> Dict:
    """读取文本文件内容（只读，不修改）。返回 content 预览。"""
    f = Path(params["file"])
    if not f.is_file():
        return {"ok": True, "skipped": True,
                "detail": f"文件不存在，跳过：{f}", "undo": []}
    try:
        text = f.read_text(encoding="utf-8", errors="replace")
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "detail": f"读取文本失败：{e}", "undo": []}
    try:
        limit = int(params.get("max_chars", 2000))
    except (TypeError, ValueError):
        limit = 2000
    return {"ok": True, "detail": f"已读取 {f.name}（{len(text)} 字符）",
            "content": text[:limit], "undo": []}


def exec_read_excel_summary(params: Dict) -> Dict:
    """只读读取 xlsx，汇总各工作表前若干行内容。"""
    from openpyxl import load_workbook

    f = Path(params["file"])
    if not f.is_file():
        return {"ok": True, "skipped": True,
                "detail": f"表格不存在，跳过：{f}", "undo": []}
    try:
        max_rows = int(params.get("max_rows", 20))
    except (TypeError, ValueError):
        max_rows = 20
    try:
        wb = load_workbook(str(f), read_only=True, data_only=True)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "detail": f"打开表格失败：{e}", "undo": []}
    lines: List[str] = []
    try:
        for ws in wb.worksheets:
            lines.append(f"【工作表】{ws.title}")
            for r_idx, row in enumerate(ws.iter_rows(values_only=True), start=1):
                if r_idx > max_rows:
                    break
                cells = ["" if c is None else str(c) for c in row]
                lines.append(" | ".join(cells))
    finally:
        wb.close()
    summary = "\n".join(lines)
    return {"ok": True, "detail": f"已读取表格 {f.name}",
            "summary": summary, "undo": []}


def exec_copy_to_desktop(params: Dict) -> Dict:
    """把单个文件复制到演示桌面；副本为新建文件，回滚时删除。"""
    import workingpet.core.config as config
    src = Path(params["source"])
    if not src.is_file():
        return {"ok": True, "skipped": True,
                "detail": f"源文件不存在，跳过：{src}", "undo": []}
    desktop = config.PLACES["桌面"]
    desktop.mkdir(parents=True, exist_ok=True)
    target = _unique_target(desktop, src.name)
    shutil.copy2(str(src), str(target))
    return {"ok": True, "detail": f"已复制到桌面：{target.name}",
            "undo": [{"kind": "text", "path": str(target), "old": None}]}


def verify_copy_to_desktop(params: Dict, result: Dict) -> Tuple[bool, str]:
    if not result.get("ok"):
        return False, result.get("detail", "复制到桌面失败")
    return True, "文件已复制到桌面"


def exec_read_clipboard(params: Dict) -> Dict:
    """读取当前剪贴板文本（只读，不修改剪贴板）。"""
    import win32clipboard

    try:
        win32clipboard.OpenClipboard()
        try:
            if win32clipboard.IsClipboardFormatAvailable(
                    win32clipboard.CF_UNICODETEXT):
                text = win32clipboard.GetClipboardData(
                    win32clipboard.CF_UNICODETEXT) or ""
            else:
                text = ""
        finally:
            win32clipboard.CloseClipboard()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "detail": f"读取剪贴板失败：{e}", "undo": []}
    return {"ok": True, "detail": "已读取剪贴板内容", "content": text, "undo": []}


# ---------- 浏览器信息动作 ----------

def exec_web_search(params: Dict) -> Dict:
    """用默认浏览器打开搜索引擎结果页。单向、不改动本地文件。"""
    import urllib.parse
    import webbrowser

    kw = str(params.get("keywords", "")).strip()
    if not kw:
        return {"ok": False, "detail": "缺少搜索关键词", "undo": []}
    url = "https://www.bing.com/search?q=" + urllib.parse.quote(kw)
    try:
        webbrowser.open(url)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "detail": f"打开搜索失败：{e}", "undo": []}
    return {"ok": True, "detail": f"已在浏览器搜索：{kw}", "undo": []}


# ================= 出行查询辅助（仅查询/预填，不登录、不代下单、不支付） =================

def _set_clipboard_with_undo(text: str) -> Dict:
    """写入剪贴板并记录执行前内容用于回滚；剪贴板不可用时降级为空回滚。"""
    import win32clipboard
    old = ""
    try:
        win32clipboard.OpenClipboard()
        try:
            if win32clipboard.IsClipboardFormatAvailable(win32clipboard.CF_UNICODETEXT):
                old = win32clipboard.GetClipboardData(win32clipboard.CF_UNICODETEXT) or ""
        finally:
            win32clipboard.CloseClipboard()
    except Exception:  # noqa: BLE001
        return {"ok": True, "undo": []}
    try:
        win32clipboard.OpenClipboard()
        try:
            win32clipboard.EmptyClipboard()
            win32clipboard.SetClipboardData(win32clipboard.CF_UNICODETEXT, text)
        finally:
            win32clipboard.CloseClipboard()
    except Exception:  # noqa: BLE001
        return {"ok": True, "undo": []}
    return {"ok": True, "undo": [{"kind": "clipboard", "old": old}]}


def exec_search_train(params: Dict) -> Dict:
    """打开 12306 余票查询页并尽量自动填好出发/到达/日期（剪贴板兜底）。

    L1：城市可解析为车站码时，直接打开带 fs/ts/date 参数的查询深链；
    车站无法匹配或日期无法识别时，回退到官网首页 + 剪贴板条件由用户手填。
    仅做查询辅助：本助手不登录 12306、不代提交订单、不支付；
    车次选择、实名核验与购票支付须由用户在官方渠道手动完成。
    params: {from_city, to_city, date(可选)}
    """
    import webbrowser

    from workingpet.integrations.rail_codes import build_train_url

    frm = str(params.get("from_city", "")).strip()
    to = str(params.get("to_city", "")).strip()
    date = str(params.get("date", "")).strip()
    if not frm or not to:
        return {"ok": False, "detail": "缺少出发地或目的地", "undo": []}

    cond = f"{frm} → {to}" + (f"，{date}出发" if date else "")
    clip = _set_clipboard_with_undo(cond)
    undo = clip.get("undo", [])
    safety = ("请在页面核对条件、手动选择车次并完成实名购票，"
              "本助手不登录、不代下单、不支付。")

    built = None
    try:
        built = build_train_url(frm, to, date or None)
    except Exception:  # noqa: BLE001 - 深链只是增强，任何异常都回退首页
        built = None

    if built and built.get("url"):
        target_url = built["url"]
        try:
            webbrowser.open(target_url)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "detail": f"打开 12306 失败：{e}", "undo": undo}

        if built.get("date"):
            filled = (f"{built['from_name']} → {built['to_name']}、"
                      f"{built['date']} 的查询条件已自动填入")
        else:
            filled = (f"{built['from_name']} → {built['to_name']} "
                      "的查询条件已自动填入")
        date_warn = ""
        if built.get("date_given") and not built.get("date_recognized"):
            date_warn = f"日期「{date}」未能自动识别，请在页面手动选择日期；"
        detail = (f"已打开 12306 余票查询页，{filled}"
                  "（若页面未自动查询，请点击“查询”按钮）。"
                  f"{date_warn}原始行程「{cond}」已复制到剪贴板备用。{safety}")
        return {"ok": True, "detail": detail, "undo": undo, "url": target_url}

    fallback_url = "https://www.12306.cn/index/"
    try:
        webbrowser.open(fallback_url)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "detail": f"打开 12306 失败：{e}", "undo": undo}
    detail = (f"未能匹配「{frm} / {to}」的车站代码，已打开 12306 首页，"
              f"行程条件「{cond}」已复制到剪贴板，请手动粘贴填写。{safety}")
    return {"ok": True, "detail": detail, "undo": undo, "url": fallback_url}


def exec_search_hotel(params: Dict) -> Dict:
    """打开酒店搜索页并预填城市/日期/关键词（复制到剪贴板兜底粘贴）。

    仅做查询辅助：本助手不登录平台、不代订房、不支付；
    选房、实名入住与支付须由用户在官方渠道手动完成。
    params: {city, check_in(可选), check_out(可选), keyword(可选)}
    """
    import webbrowser

    city = str(params.get("city", "")).strip()
    if not city:
        return {"ok": False, "detail": "缺少要查询的城市", "undo": []}
    check_in = str(params.get("check_in", "")).strip()
    check_out = str(params.get("check_out", "")).strip()
    keyword = str(params.get("keyword", "")).strip()
    parts = [f"城市：{city}"]
    if check_in:
        parts.append(f"入住：{check_in}")
    if check_out:
        parts.append(f"离店：{check_out}")
    if keyword:
        parts.append(f"关键词：{keyword}")
    cond = "；".join(parts)
    clip = _set_clipboard_with_undo(cond)
    try:
        webbrowser.open("https://hotels.ctrip.com/hotels/list")
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "detail": f"打开酒店搜索页失败：{e}", "undo": clip["undo"]}
    detail = (f"已打开酒店搜索页，条件「{cond}」已复制到剪贴板；"
              "请在页面手动挑选房源并完成预订支付，本助手不登录、不代订、不支付。")
    return {"ok": True, "detail": detail, "undo": clip["undo"]}


# ================= 系统状态查看（只读） =================

def exec_system_status(params: Dict) -> Dict:
    """只读汇总 CPU / 内存 / 磁盘 / 电池 / 进程数，不改动系统。"""
    try:
        import psutil
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "detail": f"系统监控库不可用：{e}", "undo": []}

    cpu = psutil.cpu_percent(interval=0.3)
    mem = psutil.virtual_memory()
    anchor = str(Path.cwd().anchor)
    try:
        disk = psutil.disk_usage(anchor)
        disk_txt = f"磁盘（{anchor}）：{disk.used / 1024**3:.1f} / {disk.total / 1024**3:.1f} GB（{disk.percent}%）"
    except Exception:  # noqa: BLE001
        disk_txt = "磁盘：读取失败"
    procs = len(psutil.pids())
    lines = [
        f"CPU 占用：{cpu}%",
        f"内存：{mem.used / 1024**3:.1f} / {mem.total / 1024**3:.1f} GB（{mem.percent}%）",
        disk_txt,
        f"运行进程：{procs} 个",
    ]
    battery = None
    try:
        b = psutil.sensors_battery()
        if b is not None:
            battery = b.percent
    except Exception:  # noqa: BLE001
        pass
    if battery is not None:
        lines.append(f"电池电量：{battery:.0f}%")
    status = {
        "cpu_percent": cpu, "mem_percent": mem.percent,
        "mem_used_gb": round(mem.used / 1024**3, 1),
        "mem_total_gb": round(mem.total / 1024**3, 1),
        "processes": procs, "battery": battery,
    }
    return {"ok": True, "detail": "；".join(lines), "undo": [], "status": status}


def verify_system_status(params: Dict, result: Dict) -> Tuple[bool, str]:
    if not result.get("ok"):
        return False, result.get("detail", "系统状态读取失败")
    return True, "系统状态已读取"


def verify_text_polish(params: Dict, result: Dict) -> Tuple[bool, str]:
    if not result.get("ok"):
        return False, result.get("detail", "文本处理失败")
    if not str(result.get("result", "")).strip():
        return False, "处理结果为空"
    return True, "文本处理完成"


def verify_image_batch(params: Dict, result: Dict) -> Tuple[bool, str]:
    if not result.get("ok"):
        return False, result.get("detail", "图片处理失败")
    if result.get("skipped"):
        return True, "没有可处理的图片"
    outputs = result.get("outputs") or []
    if not outputs:
        return False, "未生成图片产物"
    return True, f"已处理 {len(outputs)} 张图片"


# ================= 待办清单 =================

def exec_todo_add(params: Dict) -> Dict:
    """新增一条待办；params: {content, due(可选, YYYY-MM-DD HH:MM)}。"""
    import workingpet.storage.todo_store as todo_store
    content = str(params.get("content", "")).strip()
    if not content:
        return {"ok": False, "detail": "待办内容为空", "undo": []}
    due = str(params.get("due", "")).strip()
    item = todo_store.add(content, due)
    detail = f"已添加待办：{content}" + (f"（截止 {due}）" if due else "")
    return {"ok": True, "detail": detail, "undo": [], "todo": item}


def exec_todo_list(params: Dict) -> Dict:
    """列出未完成待办。"""
    import workingpet.storage.todo_store as todo_store
    active = todo_store.list_active()
    if not active:
        return {"ok": True, "detail": "当前没有待办事项。", "undo": [], "todos": []}
    lines = []
    for i, t in enumerate(active, start=1):
        due = f"，截止 {t['due']}" if t.get("due") else ""
        lines.append(f"{i}. {t['content']}{due}")
    return {"ok": True, "detail": "\n".join(lines), "undo": [], "todos": active}


def exec_todo_done(params: Dict) -> Dict:
    """按序号或内容/ID 标记待办完成。"""
    import workingpet.storage.todo_store as todo_store
    key = params.get("index") or params.get("content") or params.get("id")
    if todo_store.mark_done(str(key or "")):
        return {"ok": True, "detail": "已标记完成。", "undo": []}
    return {"ok": True, "skipped": True, "detail": "没找到对应的待办，未改动。", "undo": []}


# ================= 文本处理 =================

def _resolve_text(params: Dict):
    """优先读文件内容，否则取 content；无可用文本返回 None。"""
    f = params.get("file")
    if f:
        p = Path(f)
        if not p.is_file():
            return None
        return p.read_text(encoding="utf-8", errors="replace")
    c = params.get("content")
    return str(c) if c is not None else None


def exec_text_stats(params: Dict) -> Dict:
    """本地统计字数 / 行数 / 词字数量，只读不改原文。"""
    import re

    text = _resolve_text(params)
    if text is None or not text.strip():
        return {"ok": False, "detail": "缺少文本内容或可读文件", "undo": []}
    chars = len(text)
    nonspace = len(re.sub(r"\s", "", text))
    lines = [l for l in text.splitlines() if l.strip()]
    cjk = len(re.findall(r"[一-鿿]", text))
    latin = len(re.findall(r"[A-Za-z0-9]+", text))
    words = cjk + latin
    stats = {"chars": chars, "nonspace": nonspace,
             "nonempty_lines": len(lines), "words": words}
    detail = (f"字符 {chars}（不含空白 {nonspace}），非空行 {len(lines)}，"
              f"中文字 + 英文/数字词约 {words}")
    return {"ok": True, "detail": detail, "undo": [], "stats": stats}


POLISH_SYSTEM = """你是专业的中文文字编辑。根据用户要求处理给定文本，直接输出处理结果，不要解释过程。
- summary：提炼不超过 200 字的中文摘要，保留关键结论。
- translate：翻译成通顺英文；原文已是英文则译为通顺中文。
- polish：在不改变原意的前提下润色，修正语病、使表达更通顺专业。"""


def exec_text_polish(params: Dict) -> Dict:
    """走大模型做摘要 / 翻译 / 润色；模型不可用时降级返回原文并标注。"""
    from workingpet.brain.llm_client import LLMClient

    text = _resolve_text(params)
    if text is None or not text.strip():
        return {"ok": False, "detail": "缺少要处理的文本", "undo": []}
    mode = str(params.get("mode", "polish")).strip().lower()
    mode_cn = {"summary": "摘要", "translate": "翻译", "polish": "润色"}.get(mode, "润色")
    llm = LLMClient()
    result = ""
    if not llm.use_mock:
        try:
            result = llm.chat(
                f"处理方式：{mode_cn}\n\n文本：\n{text}",
                system=POLISH_SYSTEM).strip()
        except Exception:  # noqa: BLE001
            result = ""
    if not result:
        result = ("（离线模式：当前未配置可用大模型，以下为原文）\n" + text)
    return {"ok": True, "detail": result, "undo": [], "result": result, "mode": mode}


# ================= 图片批量处理（PIL） =================

_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}


def _iter_images(source: str, pattern: str = ""):
    """枚举目录中的图片：先扫顶层；顶层没有时递归子目录兜底。

    返回去重后的 Path 列表（调用方按可迭代对象使用即可）。
    """
    src = Path(source)
    if not src.is_dir():
        return []
    pats = [p.strip() for p in (pattern or "").split(",") if p.strip()] or ["*"]
    result, seen = [], set()

    def _collect(recursive: bool):
        for pat in pats:
            it = src.rglob(pat) if recursive else src.glob(pat)
            for f in it:
                try:
                    if f.is_file() and f.suffix.lower() in _IMAGE_EXTS and f not in seen:
                        seen.add(f)
                        result.append(f)
                except OSError:
                    continue

    _collect(False)
    if not result:
        _collect(True)
    return result


def exec_image_resize(params: Dict) -> Dict:
    """批量缩放图片到目标宽高或按比例；输出到 dest 目录，可回滚删除。"""
    from PIL import Image

    source = str(params.get("source", "")).strip()
    dest = Path(str(params.get("dest", "")).strip())
    if not source or not str(dest):
        return {"ok": False, "detail": "缺少图片目录或输出目录", "undo": []}
    try:
        width = int(params.get("width") or 0)
        height = int(params.get("height") or 0)
        scale = float(params.get("scale") or 0)
    except (TypeError, ValueError):
        return {"ok": False, "detail": "宽高/比例参数格式不正确", "undo": []}
    if width <= 0 and height <= 0 and scale <= 0:
        return {"ok": False, "detail": "需提供 width、height 或 scale 之一", "undo": []}

    dest.mkdir(parents=True, exist_ok=True)
    undo, outputs, count = [], [], 0
    errors = []
    for img in _iter_images(source, str(params.get("pattern", ""))):
        try:
            with Image.open(img) as im:
                w, h = im.size
                if width and height:
                    size = (width, height)
                elif width:
                    size = (width, round(h * width / w))
                elif height:
                    size = (round(w * height / h), height)
                else:
                    size = (round(w * scale), round(h * scale))
                out = im.resize(size, Image.Resampling.LANCZOS)
                target = dest / img.name
                if out.mode in ("RGBA", "P") and target.suffix.lower() in (".jpg", ".jpeg"):
                    out = out.convert("RGB")
                out.save(str(target))
                outputs.append(target)
                undo.append({"kind": "text", "path": str(target), "old": None})
                count += 1
        except Exception as e:  # noqa: BLE001
            errors.append(f"{img.name}: {e}")
    if count == 0:
        return {"ok": True, "skipped": True, "detail": "目录下没有可处理的图片。", "undo": []}
    detail = f"已缩放 {count} 张图片到：{dest}"
    if errors:
        detail += "；部分失败：" + "；".join(errors[:3])
    return {"ok": True, "detail": detail, "undo": undo, "outputs": [str(o) for o in outputs]}


def exec_image_convert(params: Dict) -> Dict:
    """批量转换图片格式（png/jpg/webp）；输出到 dest 目录，可回滚删除。"""
    from PIL import Image

    source = str(params.get("source", "")).strip()
    dest = Path(str(params.get("dest", "")).strip())
    target_fmt = str(params.get("format", "")).strip().lower()
    if target_fmt not in ("png", "jpg", "jpeg", "webp"):
        return {"ok": False, "detail": "目标格式仅支持 png/jpg/webp", "undo": []}
    if not source or not str(dest):
        return {"ok": False, "detail": "缺少图片目录或输出目录", "undo": []}

    pil_fmt = "JPEG" if target_fmt in ("jpg", "jpeg") else target_fmt.upper()
    dest.mkdir(parents=True, exist_ok=True)
    undo, outputs, count = [], [], 0
    for img in _iter_images(source, str(params.get("pattern", ""))):
        try:
            with Image.open(img) as im:
                if pil_fmt == "JPEG":
                    im = im.convert("RGB")
                target = dest / (img.stem + "." + ("jpg" if pil_fmt == "JPEG" else target_fmt))
                im.save(str(target), pil_fmt)
                outputs.append(target)
                undo.append({"kind": "text", "path": str(target), "old": None})
                count += 1
        except Exception:  # noqa: BLE001
            continue
    if count == 0:
        return {"ok": True, "skipped": True, "detail": "目录下没有可转换的图片。", "undo": []}
    return {"ok": True, "detail": f"已转换 {count} 张图片为 {target_fmt}：{dest}",
            "undo": undo, "outputs": [str(o) for o in outputs]}


# ================= 注册表 =================
ACTIONS = {
    "create_folder": {"exec": exec_create_folder, "verify": verify_path_exists},
    "move_files": {"exec": exec_move_files, "verify": verify_moved},
    "copy_files": {"exec": exec_copy_files, "verify": verify_copied},
    "rename_files": {"exec": exec_rename_files, "verify": verify_renamed},
    "rename_file": {"exec": exec_rename_file, "verify": verify_rename_file},
    "fill_excel": {"exec": exec_fill_excel, "verify": verify_fill_excel},
    "generate_document": {"exec": exec_generate_document, "verify": verify_generate_document},
    "write_text_file": {"exec": exec_write_text_file, "verify": verify_write_text_file},
    "clipboard_set": {"exec": exec_clipboard_set, "verify": verify_clipboard_set},
    "launch_app": {"exec": exec_launch_app, "verify": verify_launch_app},
    "organize_files": {"exec": exec_organize_files, "verify": verify_organize_files},
    "find_files": {"exec": exec_find_files, "verify": verify_find_files},
    "batch_rename": {"exec": exec_batch_rename, "verify": verify_renamed},
    "compress_files": {"exec": exec_compress_files, "verify": verify_compress_files},
    "extract_archive": {"exec": exec_extract_archive, "verify": verify_extract_archive},
    "find_duplicates": {"exec": exec_find_duplicates, "verify": verify_find_duplicates},
    "cleanup_duplicates": {"exec": exec_cleanup_duplicates, "verify": verify_cleanup_duplicates},
    "open_url": {"exec": exec_open_url, "verify": verify_open_url},
    "search_papers": {"exec": exec_search_papers, "verify": verify_search_papers},
    "analyze_paper": {"exec": exec_analyze_paper, "verify": verify_analyze_paper},
    # 系统桌面动作
    "lock_screen": {"exec": exec_lock_screen, "verify": _verify_launch_like},
    "shutdown_timer": {"exec": exec_shutdown_timer, "verify": _verify_launch_like},
    "screenshot": {"exec": exec_screenshot, "verify": verify_screenshot},
    "empty_recycle_bin": {"exec": exec_empty_recycle_bin, "verify": _verify_launch_like},
    "open_folder": {"exec": exec_open_folder, "verify": _verify_launch_like},
    "create_shortcut": {"exec": exec_create_shortcut, "verify": verify_create_shortcut},
    # 文件 / 办公读取类
    "read_text_file": {"exec": exec_read_text_file, "verify": _verify_launch_like},
    "read_excel_summary": {"exec": exec_read_excel_summary, "verify": _verify_launch_like},
    "copy_to_desktop": {"exec": exec_copy_to_desktop, "verify": verify_copy_to_desktop},
    "read_clipboard": {"exec": exec_read_clipboard, "verify": _verify_launch_like},
    # 浏览器信息
    "web_search": {"exec": exec_web_search, "verify": _verify_launch_like},
    # 出行查询辅助（仅查询预填，不登录/不代下单/不支付）
    "search_train": {"exec": exec_search_train, "verify": _verify_launch_like},
    "search_hotel": {"exec": exec_search_hotel, "verify": _verify_launch_like},
    # 系统状态 / 待办 / 文本 / 图片
    "system_status": {"exec": exec_system_status, "verify": verify_system_status},
    "todo_add": {"exec": exec_todo_add, "verify": _verify_launch_like},
    "todo_list": {"exec": exec_todo_list, "verify": _verify_launch_like},
    "todo_done": {"exec": exec_todo_done, "verify": _verify_launch_like},
    "text_stats": {"exec": exec_text_stats, "verify": _verify_launch_like},
    "text_polish": {"exec": exec_text_polish, "verify": verify_text_polish},
    "image_resize": {"exec": exec_image_resize, "verify": verify_image_batch},
    "image_convert": {"exec": exec_image_convert, "verify": verify_image_batch},
}