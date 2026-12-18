# -*- coding: utf-8 -*-
"""桌面 UI 自动化封装（MVP-2：WPS 表单填写场景）。

用户环境默认使用 WPS Office（et.exe=表格、wps.exe=文字、wpp.exe=演示）。
本模块打通「真实操作 WPS 表格界面」链路：
    打开文件 -> Desktop 扫描找窗口 -> 按 PID 连接 -> Ctrl+G 定位单元格
    -> 输入内容 -> Ctrl+S 保存 -> Alt+F4 关闭 -> 等待进程退出释放文件

关键经验（来自本机实测）：
- et.exe 是启动器壳，启动后会退出，真正表格窗口由 wps.exe 承载；
- 窗口标题格式：「文件名.xlsx - WPS Office」，类名 KPromeMainWindow；
- pywinauto connect(title_re=...) 对 WPS 窗口不稳定，改用 Desktop 扫描
  找到窗口后按 process_id 连接，最可靠；
- 关闭窗口后必须等待 wps.exe 进程退出，否则文件句柄残留导致无法读回；
- 单元格定位用键盘导航 Ctrl+G（WPS 兼容 Excel 快捷键），比 UIA 控件树可靠。
"""
import ctypes
import os
import subprocess
import time
from ctypes import wintypes
from pathlib import Path
from typing import Optional, Tuple

# WPS Office 安装路径（本机实测：D:\WPS Office\12.1.0.16729\office6）
WPS_DIR = r"D:\WPS Office\12.1.0.16729\office6"
ET_EXE = os.path.join(WPS_DIR, "et.exe")   # 表格
WPS_EXE = os.path.join(WPS_DIR, "wps.exe")  # 文字（统一主进程）
WPP_EXE = os.path.join(WPS_DIR, "wpp.exe")  # 演示


# ================= 可靠文本输入（修复中文 IME 丢字） =================
#
# 问题：pywinauto 的 type_keys / pyautogui.typewrite 逐字符发送按键，
# 中文要经过输入法（IME）合成，连续快速发送时合成状态互相竞争，
# 表现为随机丢字、漏字；pyautogui.typewrite 甚至直接忽略非 ASCII 字符。
#
# 方案：把整串文本一次性写入剪贴板（CF_UNICODETEXT），再发一次 Ctrl+V
# 粘贴。整串进入，不经过 IME、不逐字符，从根本上消除丢字。
# 输入完成后恢复用户原剪贴板内容，避免污染。

# 剪贴板格式与全局内存标志
_CF_UNICODETEXT = 13
_GMEM_MOVEABLE = 0x0002
_GMEM_ZEROINIT = 0x0040
_clip_api = None


def _clip():
    """惰性初始化 user32/kernel32 的剪贴板函数签名（64 位句柄必须声明类型）。"""
    global _clip_api
    if _clip_api is None:
        u = ctypes.windll.user32
        k = ctypes.windll.kernel32
        u.OpenClipboard.argtypes = [wintypes.HWND]
        u.OpenClipboard.restype = wintypes.BOOL
        u.EmptyClipboard.restype = wintypes.BOOL
        u.CloseClipboard.restype = wintypes.BOOL
        u.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
        u.IsClipboardFormatAvailable.restype = wintypes.BOOL
        u.GetClipboardData.argtypes = [wintypes.UINT]
        u.GetClipboardData.restype = wintypes.HANDLE
        u.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
        u.SetClipboardData.restype = wintypes.HANDLE
        k.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
        k.GlobalAlloc.restype = wintypes.HGLOBAL
        k.GlobalLock.argtypes = [wintypes.HGLOBAL]
        k.GlobalLock.restype = wintypes.LPVOID
        k.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
        k.GlobalUnlock.restype = wintypes.BOOL
        k.GlobalFree.argtypes = [wintypes.HGLOBAL]
        k.GlobalFree.restype = wintypes.HGLOBAL
        _clip_api = (u, k)
    return _clip_api


def _open_clipboard(retries: int = 5, delay: float = 0.1):
    """打开剪贴板，其他程序占用时重试；返回是否成功。"""
    u, _ = _clip()
    for _ in range(retries):
        if u.OpenClipboard(None):
            return True
        time.sleep(delay)
    return False


def _close_clipboard() -> None:
    u, _ = _clip()
    try:
        u.CloseClipboard()
    except Exception:  # noqa: BLE001
        pass


def get_clipboard_text():
    """读取剪贴板文本；无文本或失败返回 None。

    优先走 ctypes 原生 API；极端情况下退回 pywin32。
    """
    if not _open_clipboard():
        return None
    try:
        u, k = _clip()
        if not u.IsClipboardFormatAvailable(_CF_UNICODETEXT):
            return None
        handle = u.GetClipboardData(_CF_UNICODETEXT)
        if not handle:
            return None
        ptr = k.GlobalLock(handle)
        if not ptr:
            return None
        try:
            return ctypes.wstring_at(ptr)
        finally:
            k.GlobalUnlock(handle)
    except Exception:  # noqa: BLE001
        try:
            import win32clipboard
            import win32con
            return win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
        except Exception:  # noqa: BLE001
            return None
    finally:
        _close_clipboard()


def set_clipboard_text(text: str) -> bool:
    """把整串文本以 CF_UNICODETEXT 写入剪贴板，返回是否成功。

    实测 pywin32 的 SetClipboardData 在 WPS 正监听剪贴板、且同进程刚做过
    键盘/UIA 注入时可能触发原生堆损坏（0xC0000374）；直接调用
    user32/kernel32 全局内存 API 稳定，pywin32 仅作兜底。
    """
    if not _open_clipboard():
        return False
    handle = None
    transferred = False
    try:
        u, k = _clip()
        if not u.EmptyClipboard():
            return False
        buf = (str(text) + "\0").encode("utf-16-le")
        handle = k.GlobalAlloc(_GMEM_MOVEABLE | _GMEM_ZEROINIT, len(buf))
        if not handle:
            return False
        ptr = k.GlobalLock(handle)
        if not ptr:
            return False
        ctypes.memmove(ptr, buf, len(buf))
        k.GlobalUnlock(handle)
        # SetClipboardData 成功后内存所有权移交系统，不能再 GlobalFree。
        if u.SetClipboardData(_CF_UNICODETEXT, handle):
            transferred = True
            return True
    except Exception:  # noqa: BLE001
        pass
    finally:
        if handle and not transferred:
            try:
                _, k = _clip()
                k.GlobalFree(handle)
            except Exception:  # noqa: BLE001
                pass
        _close_clipboard()

    # ctypes 路径失败时，退回 pywin32 再试一次。
    try:
        import win32clipboard
        import win32con
        if _open_clipboard():
            try:
                win32clipboard.EmptyClipboard()
                win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, str(text))
                return True
            finally:
                _close_clipboard()
    except Exception:  # noqa: BLE001
        pass
    return False


def clear_clipboard() -> None:
    if _open_clipboard():
        try:
            u, _ = _clip()
            u.EmptyClipboard()
        finally:
            _close_clipboard()


def _restore_clipboard(old):
    """恢复粘贴前的剪贴板内容；原来无文本则清空。"""
    time.sleep(0.25)  # 等目标程序确实取走粘贴内容
    if old is None:
        clear_clipboard()
    else:
        set_clipboard_text(old)


def paste_text(win, text: str, restore: bool = True) -> bool:
    """向 pywinauto 窗口整串粘贴文本（中文不丢字）。

    成功返回 True；剪贴板不可用时退回 type_keys（仅英文可靠）并返回 False。
    """
    old = get_clipboard_text() if restore else None
    if not set_clipboard_text(text):
        try:
            win.type_keys(str(text), with_spaces=True)
        finally:
            pass
        return False
    time.sleep(0.15)
    try:
        win.set_focus()
    except Exception:  # noqa: BLE001
        pass
    win.type_keys("^v")
    time.sleep(0.4)
    if restore:
        _restore_clipboard(old)
    return True


# ================= WPS 表格：打开 / 连接 / 填写 / 保存关闭 =================

def open_spreadsheet(file_path: str) -> bool:
    """用 WPS 表格打开 xlsx 文件。et.exe 启动后会退出，真正窗口在 wps.exe。"""
    p = Path(file_path)
    if not p.exists():
        return False
    try:
        subprocess.Popen([ET_EXE, str(p)])
        return True
    except Exception:  # noqa: BLE001
        return False


def _connect_wps_window(file_name: str, timeout: float = 30) -> Tuple[Optional[object], Optional[object]]:
    """扫描顶层窗口，找到标题含 file_name 的 WPS 文档窗口并精确绑定其句柄。

    关键：不能用 app.top_window()——同一 wps.exe 进程可能同时存在 WPS 首页、
    登录/云服务辅助窗（类名/标题如 "wpsoffice"）等多个顶层窗口，top_window()
    可能返回非文档窗口，导致按键与保存快捷键全部发错目标。这里始终返回按标题
    命中的那个 hwnd 对应的窗口包装。
    """
    from pywinauto import Application, Desktop

    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            candidates = []
            for w in Desktop(backend="uia").windows():
                try:
                    title = w.window_text() or ""
                    if file_name in title and "WPS" in title:
                        hwnd = getattr(w, "handle", None)
                        if hwnd is None:
                            hwnd = getattr(w.element_info, "handle", None)
                        candidates.append((w, hwnd))
                except Exception:  # noqa: BLE001
                    continue
            if candidates:
                # 优先取带原生句柄且当前可见的文档窗口。
                w, hwnd = candidates[-1]
                pid = w.process_id()
                app = Application(backend="uia").connect(process=pid, timeout=5)
                if hwnd:
                    win = app.window(handle=hwnd)
                else:
                    win = w
                try:
                    win.wait("exists enabled visible", timeout=8)
                except Exception:  # noqa: BLE001
                    pass
                return app, win
        except Exception:  # noqa: BLE001
            pass
        time.sleep(1)
    return None, None


def connect_spreadsheet(file_name: str, timeout: float = 30) -> Tuple[Optional[object], Optional[object]]:
    """连接标题含 file_name 的 WPS 表格窗口，返回 (Application, Window)。"""
    return _connect_wps_window(file_name, timeout)


def fill_cell(win, address: str, value: str) -> None:
    """在 WPS 表格中把 value 填入指定单元格。

    定位策略（本机实测最可靠）：先 Escape 退出编辑状态 -> Ctrl+Home
    回到 A1 -> 用 Down/Right 方向键导航到目标单元格 -> 输入内容。
    不依赖 Ctrl+G 定位对话框（WPS 中该对话框焦点不稳定）。
    支持 A-Z 单列（课程演示足够）。
    """
    try:
        win.set_focus()
    except Exception:
        pass
    time.sleep(0.3)

    # 退出可能的编辑状态，回到 A1
    win.type_keys("{ESC}")
    time.sleep(0.2)
    win.type_keys("^{HOME}")
    time.sleep(0.5)

    # 解析单元格地址（如 B2 -> col=2, row=2）
    col_letter = address[0].upper()
    row_num = int(address[1:])
    col_idx = ord(col_letter) - ord("A") + 1

    # 方向键导航
    for _ in range(row_num - 1):
        win.type_keys("{DOWN}")
        time.sleep(0.05)
    for _ in range(col_idx - 1):
        win.type_keys("{RIGHT}")
        time.sleep(0.05)
    time.sleep(0.3)

    # 输入内容（不按 Enter，避免光标移动影响下一次定位）
    # 中文整串走剪贴板粘贴，避免 type_keys 逐字经 IME 合成导致丢字；
    # 去掉制表符，防止粘贴时跳到相邻单元格。
    value = str(value).replace("\t", " ").replace("\r", "").replace("\n", " ")
    paste_text(win, value)
    time.sleep(0.5)


def save_and_close(win, wait_process_exit: bool = True) -> None:
    """Ctrl+S 保存，Alt+F4 关闭，并等待目标文档窗口关闭以释放文件句柄。"""
    hwnd = None
    try:
        hwnd = win.handle
    except Exception:  # noqa: BLE001
        pass

    try:
        win.set_focus()
        time.sleep(0.3)
        win.type_keys("^s")
        time.sleep(2.0)
        win.type_keys("%{F4}")
    except Exception:  # noqa: BLE001
        pass

    # 只等待“本次操作的文档窗口”消失：同一个 wps.exe 可能还开着别的文档或
    # WPS 首页/托盘驻留，以“所有 wps.exe 退出”为判据会无谓等到超时。
    if hwnd:
        deadline = time.time() + 10
        while time.time() < deadline:
            try:
                import win32gui
                if not win32gui.IsWindow(hwnd) or not win32gui.IsWindowVisible(hwnd):
                    break
            except Exception:  # noqa: BLE001
                break
            time.sleep(0.5)
    elif wait_process_exit:
        deadline = time.time() + 15
        while time.time() < deadline:
            try:
                import psutil
                alive = any(
                    (p.info["name"] or "").lower() == "wps.exe"
                    for p in psutil.process_iter(["name"])
                )
                if not alive:
                    break
            except Exception:  # noqa: BLE001
                break
            time.sleep(1)


def focus_editor(win) -> None:
    """把输入焦点显式落到 WPS 文档/表格的编辑区。

    WPS 刚打开时焦点可能停在启动页/功能区，首次粘贴会丢失；优先点击 UIA
    的 Document/Edit 控件，读不到时点击窗口客户区中部（避开顶部功能区）。
    """
    try:
        win.set_focus()
    except Exception:  # noqa: BLE001
        pass
    time.sleep(0.4)

    clicked = False
    try:
        for control_type in ("Document", "Edit"):
            try:
                ctrl = win.child_window(control_type=control_type)
                if ctrl.exists(timeout=2):
                    ctrl.click_input()
                    clicked = True
                    break
            except Exception:  # noqa: BLE001
                continue
    except Exception:  # noqa: BLE001
        pass

    if not clicked:
        try:
            import pyautogui
            rect = win.rectangle()
            x = (rect.left + rect.right) // 2
            # 顶部约 25%~35% 是功能区，取 40% 高度确保落在编辑网格/正文区。
            y = rect.top + int((rect.bottom - rect.top) * 0.4)
            pyautogui.click(x, y)
            clicked = True
        except Exception:  # noqa: BLE001
            pass

    time.sleep(0.5)


def wait_file_writable(file_path: str, timeout: float = 15) -> bool:
    """轮询等待文件可写（WPS 关闭后句柄释放）。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if os.access(file_path, os.W_OK):
                # 再尝试 open 确认
                with open(file_path, "ab"):
                    pass
                return True
        except Exception:
            pass
        time.sleep(1)
    return False


# ================= WPS 文字：打开 / 连接 / 输入 / 格式化 / 保存关闭 =================

def open_document(file_path: str) -> bool:
    """用 WPS 文字打开 docx 文件。wps.exe 是文字组件主进程。"""
    p = Path(file_path)
    if not p.exists():
        return False
    try:
        subprocess.Popen([WPS_EXE, str(p)])
        return True
    except Exception:  # noqa: BLE001
        return False


def connect_document(file_name: str, timeout: float = 30) -> Tuple[Optional[object], Optional[object]]:
    """连接标题含 file_name 的 WPS 文字窗口，返回 (Application, Window)。"""
    return _connect_wps_window(file_name, timeout)


def type_paragraph(win, text: str) -> None:
    """在 WPS 文字中输入一段正文并回车换行。

    整串走剪贴板粘贴，中文不丢字（不再用 type_keys 逐字发送）。
    """
    try:
        win.set_focus()
    except Exception:
        pass
    time.sleep(0.3)
    paste_text(win, str(text))
    win.type_keys("{ENTER}")
    time.sleep(0.3)


def apply_heading(win, level: int = 1) -> None:
    """对当前段落应用标题样式（WPS 兼容 Ctrl+Alt+1/2/3）。"""
    try:
        win.set_focus()
    except Exception:
        pass
    time.sleep(0.2)
    if level == 1:
        win.type_keys("^%1")
    elif level == 2:
        win.type_keys("^%2")
    elif level == 3:
        win.type_keys("^%3")
    time.sleep(0.3)


def apply_bold(win) -> None:
    """对当前选中文本应用加粗（Ctrl+B）。"""
    try:
        win.set_focus()
    except Exception:
        pass
    time.sleep(0.2)
    win.type_keys("^b")
    time.sleep(0.2)


def apply_center(win) -> None:
    """当前段落居中对齐（Ctrl+E）。"""
    try:
        win.set_focus()
    except Exception:
        pass
    time.sleep(0.2)
    win.type_keys("^e")
    time.sleep(0.2)


def save_document_as(win, file_path: str) -> None:
    """另存为指定路径（F12 另存为对话框，输入路径回车）。"""
    try:
        win.set_focus()
    except Exception:
        pass
    time.sleep(0.3)
    win.type_keys("{F12}")
    time.sleep(1.5)
    paste_text(win, str(file_path))
    time.sleep(0.5)
    win.type_keys("{ENTER}")
    time.sleep(2.0)


# ================= 通用窗口 / 坐标兜底（MVP-1 原有封装） =================

def locate_window(title_part: str) -> Optional["object"]:
    """按窗口标题片段定位顶层窗口，返回 Application 对象或 None。"""
    try:
        from pywinauto import Application
        return Application(backend="uia").connect(title_re=f".*{title_part}.*")
    except Exception:  # noqa: BLE001
        return None


def find_control(app, control_type: str, name: str) -> Optional["object"]:
    """在活动窗口内按 控件类型 + 名称 定位子控件。"""
    try:
        dlg = app.top_window()
        return dlg.child_window(control_type=control_type, title=name)
    except Exception:  # noqa: BLE001
        return None


def click_coord(x: int, y: int, duration: float = 0.1) -> None:
    """坐标级点击兜底：用于自绘控件、图形界面等 UIA 读不到的场景。"""
    import pyautogui
    pyautogui.click(x, y, duration=duration)


def type_text(text: str, interval: float = 0.02) -> None:
    """向当前焦点控件输入文本。

    含中文等非 ASCII 字符时走剪贴板整串粘贴（pyautogui.typewrite
    只支持键盘上的字符，会直接丢弃中文）；纯英文/数字沿用逐字符输入。
    """
    import pyautogui
    if any(ord(ch) > 127 for ch in str(text)):
        old = get_clipboard_text()
        if set_clipboard_text(text):
            time.sleep(0.15)
            pyautogui.hotkey("ctrl", "v")
            _restore_clipboard(old)
            return
    pyautogui.typewrite(text, interval=interval)


# ================= WPS COM 原生自动化（首选稳定通道） =================
#
# 模拟键盘/坐标的 UI 通道受 Windows 前台锁、WPS 启动焦点、登录/云弹窗和文件
# 句柄延迟释放影响，无人值守时偶发首次粘贴丢失或保存关闭超时。WPS 注册了与
# Office 兼容的 COM 组件（表格 Ket.Application、文字 KWps.Application），
# 直接走对象模型写入/排版/保存，快速稳定；Visible=True 时屏幕上仍能看到 WPS
# 真实执行。COM 不可用或抛错时，actions 自动回退到上面的 UI 点击通道。

COM_EXCEL_PROGIDS = ("Ket.Application", "ET.Application", "Excel.Application")
COM_WORD_PROGIDS = ("KWps.Application", "Wps.Application", "Word.Application")


def _com_init_thread():
    """在可能的工作线程中初始化 COM；返回 pythoncom（用于收尾），失败返回 None。"""
    try:
        import pythoncom
        pythoncom.CoInitialize()
        return pythoncom
    except Exception:  # noqa: BLE001
        return None


def _com_create(progids, visible: bool = True):
    """按候选 ProgID 依次创建 COM 实例，返回 (app, progid)。"""
    import win32com.client as win32

    last_err = None
    for progid in progids:
        app = None
        try:
            app = win32.DispatchEx(progid)
            try:
                app.Visible = visible
            except Exception:  # noqa: BLE001
                pass
            try:
                # Excel: False 关闭告警；Word: 0 = wdAlertsNone。0 对两者均可用。
                app.DisplayAlerts = 0
            except Exception:  # noqa: BLE001
                pass
            return app, progid
        except Exception as ex:  # noqa: BLE001
            last_err = ex
            if app is not None:
                try:
                    app.Quit()
                except Exception:  # noqa: BLE001
                    pass
    raise last_err or RuntimeError("没有可用的 WPS/Office COM 组件")


def com_fill_excel(file_path: str, entries, visible: bool = True) -> str:
    """通过 WPS 表格 COM 写入单元格并保存关闭。

    entries: [{"address": "A2", "value": ...}, ...]；成功返回 ProgID，
    失败时不保存并抛出异常，由调用方回退 UI 通道。
    """
    pythoncom = _com_init_thread()
    app = None
    wb = None
    try:
        app, progid = _com_create(COM_EXCEL_PROGIDS, visible)
        wb = app.Workbooks.Open(str(file_path))
        sheet = wb.ActiveSheet
        for entry in entries:
            sheet.Range(str(entry["address"])).Value = entry["value"]
        wb.Save()
        return progid
    finally:
        # 已 Save 且 DisplayAlerts=0，Quit 会直接关闭工作簿；全函数只在此退出
        # 一次，避免 WPS 进程随最后一个文档关闭后再调 Quit 触发 RPC 不可用。
        if app is not None:
            try:
                app.Quit()
            except Exception:  # noqa: BLE001
                pass
        if pythoncom is not None:
            try:
                pythoncom.CoUninitialize()
            except Exception:  # noqa: BLE001
                pass


def com_generate_document(output_file: str, title: str, lines, visible: bool = True) -> str:
    """通过 WPS 文字 COM 新建文档：居中加粗标题 + 空行 + 正文行，另存为 docx。

    lines 为已格式化的正文段落字符串列表；成功返回 ProgID，失败抛出异常。
    """
    pythoncom = _com_init_thread()
    app = None
    doc = None
    try:
        app, progid = _com_create(COM_WORD_PROGIDS, visible)
        doc = app.Documents.Add()
        sel = app.Selection

        try:
            sel.Style = -2  # wdStyleHeading1
        except Exception:  # noqa: BLE001
            try:
                sel.Style = "标题 1"
            except Exception:  # noqa: BLE001
                sel.Style = "Heading 1"
        try:
            sel.ParagraphFormat.Alignment = 1  # 居中
            sel.Font.Bold = True
            sel.Font.Size = 18
        except Exception:  # noqa: BLE001
            pass
        sel.TypeText(str(title))
        sel.TypeParagraph()

        # 回到正文样式并留一个空行。
        try:
            sel.Style = -1  # wdStyleNormal
            sel.ParagraphFormat.Alignment = 0  # 左对齐
            sel.Font.Bold = False
            sel.Font.Size = 11
        except Exception:  # noqa: BLE001
            pass
        sel.TypeParagraph()
        for line in lines:
            sel.TypeText(str(line))
            sel.TypeParagraph()

        # FileFormat=12 => wdFormatXMLDocument(.docx)；已另存且关闭告警，
        # 统一交给 finally 的 Quit 关闭，避免重复 Close/Quit 引发 RPC 断开。
        doc.SaveAs(str(output_file), 12)
        return progid
    finally:
        if app is not None:
            try:
                app.Quit()
            except Exception:  # noqa: BLE001
                pass
        if pythoncom is not None:
            try:
                pythoncom.CoUninitialize()
            except Exception:  # noqa: BLE001
                pass
