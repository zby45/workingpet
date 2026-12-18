# -*- coding: utf-8 -*-
"""Working Pet 简单外壳（M1）。

功能：
  - 以透明 PNG 为形象的无边框、透明、置顶桌宠，可拖动；
  - 顶部输入条：自然语言下达指令，回车 / 点“发送”；
  - 气泡：显示思考状态、回复与执行计划；
  - 人在回路：confirm_required 时给出“确认执行 / 取消”；
  - 系统托盘与右键菜单：显示、隐藏、聚焦输入、退出；
  - Agent 在独立 QThread 中运行，LLM 调用与自动化不卡 UI。
核心 DesktopAgent 不做任何改动，仅通过 receive / proceed 两个入口驱动。
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from workingpet.core.app_paths import RES_DIR, PET_PNG
sys.path.insert(0, str(RES_DIR))

from PySide6.QtCore import (Qt, QObject, Signal, Slot, QThread, QPoint,
                            QTimer)
from PySide6.QtGui import QPixmap, QIcon, QFont
from PySide6.QtWidgets import (
    QApplication, QWidget, QLabel, QLineEdit, QPushButton, QMenu,
    QSystemTrayIcon, QMessageBox, QDialog, QTextEdit, QVBoxLayout,
    QListWidget, QListWidgetItem, QFileDialog, QHBoxLayout,
)

import workingpet.core.config as config
from workingpet.brain.agent import DesktopAgent
from workingpet.core.events import CallbackListener
from settings_dialog import SettingsDialog
from memory_dialog import MemoryDialog
from task_history_dialog import TaskHistoryDialog
import workingpet.channels.stt as stt
import workingpet.storage.schedule_store as schedule_store
import workingpet.storage.reminder_store as reminder_store
import workingpet.storage.todo_store as todo_store
import workingpet.storage.knowledge_base as knowledge_base
import workingpet.channels.vision as vision
from schedule_dialog import ScheduleDialog
from snippet_dialog import SnippetDialog
from hotkey import GlobalHotkey, VK_CODES, MOD_ALT, MOD_CONTROL, MOD_SHIFT
from emotion import (emotion_for_event, detect_user_emotion,
                    IDLE, THINKING, WAITING, WORKING, HAPPY, SAD)
from pet_character import PetCharacter
from tts import speaker
import workingpet.interface.web_dashboard as web_dashboard
def apply_autostart(enable: bool):
    """写入/清除当前用户开机自启（HKCU Run，无需管理员权限）。"""
    try:
        import winreg, sys
        root = r"Software\Microsoft\Windows\CurrentVersion\Run"
        name = "WorkingPet"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, root, 0,
                            winreg.KEY_SET_VALUE) as k:
            if enable:
                winreg.SetValueEx(k, name, 0, winreg.REG_SZ, sys.executable)
            else:
                try:
                    winreg.DeleteValue(k, name)
                except FileNotFoundError:
                    pass
    except OSError:
        pass

_HK_MODS = {
    "Ctrl + Alt": MOD_CONTROL | MOD_ALT,
    "Ctrl + Shift": MOD_CONTROL | MOD_SHIFT,
    "Alt + Shift": MOD_ALT | MOD_SHIFT,
}

# 画布尺寸
CW = 320
TOP = 44          # 输入条区域高度
BUB_H = 118       # 气泡区域高度
MH = 10           # 底部留白


class AgentWorker(QObject):
    """在子线程里跑 Agent，避免网络 / 自动化阻塞界面。"""
    got = Signal(object)
    event = Signal(object)

    def __init__(self, agent):
        super().__init__()
        self.agent = agent

    @Slot(str, str)
    def do_receive(self, text, source="文本"):
        self.got.emit(self.agent.receive(text, source))

    @Slot(bool)
    def do_proceed(self, approved):
        self.got.emit(self.agent.proceed(approved))


class VoiceWorker(QThread):
    """子线程里录音识别，避免阻塞界面。"""
    done = Signal(object)

    def run(self):
        self.done.emit(stt.listen_once())


class _KBWorker(QObject):
    """子线程里跑索引/问答，避免阻塞界面。"""
    done = Signal(object)

    def __init__(self, fn):
        super().__init__()
        self._fn = fn

    @Slot()
    def run(self):
        self.done.emit(self._fn())


class PetWindow(QWidget):
    ask = Signal(str, str)
    approve = Signal(bool)

    def __init__(self, agent=None):
        super().__init__(
            f=Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
        )
        self.agent = agent
        self.setAttribute(Qt.WA_TranslucentBackground)
        self._drag_offset = None

        pix = QPixmap(str(PET_PNG))
        self.base_pix = pix
        pw, ph = pix.width(), pix.height()
        CH = TOP + BUB_H + ph + MH + PetCharacter.MARGIN_TOP
        self.setFixedSize(CW, CH)

        # ---- 角色（程序化轻动画，贴底居中；可选闭眼贴图自动眨眼） ----
        self.emotion = IDLE
        self._user_emo = {}
        self._pending_voice = False
        blink_path = PET_PNG.parent / "pet_blink.png"
        blink_pix = QPixmap(str(blink_path)) if blink_path.exists() else None
        self.pet = PetCharacter(pix, blink_pix, self)
        cw2, ch2 = self.pet.width(), self.pet.height()
        self.pet.setGeometry((CW - cw2) // 2, TOP + BUB_H, cw2, ch2)
        # 语音播报开关（默认关闭，可在设置面板打开）
        speaker.set_enabled(bool(config.load_llm_config().get('tts_enabled', False)))
        speaker.set_rate(int(config.load_llm_config().get('tts_rate', 0) or 0))
        self.set_emotion(IDLE)
        QTimer.singleShot(1200, lambda: self.pet.greet())

        # ---- 气泡 ----
        self.bubble = QLabel(self)
        self.bubble.setWordWrap(True)
        self.bubble.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.bubble.setGeometry(10, TOP, CW - 20, BUB_H)
        self.bubble.setStyleSheet(
            "QLabel{background:rgba(255,255,255,238);color:rgb(45,45,45);"
            "border:1px solid rgb(210,206,196);border-radius:12px;"
            "padding:8px 10px;font-size:11.5px;}"
        )
        self.bubble.hide()

        # ---- 输入模式控件 ----
        self.input = QLineEdit(self)
        self.input.setPlaceholderText("说点什么，回车发送…")
        self.input.setGeometry(8, 8, 232, 30)
        self.input.setStyleSheet(
            "QLineEdit{background:rgba(255,255,255,240);color:rgb(30,30,30);"
            "border:1px solid rgb(200,196,186);border-radius:8px;"
            "padding:2px 8px;font-size:12px;}"
            "QLineEdit:focus{border:1px solid rgb(0,47,167);}"
            "QLineEdit::placeholder{color:rgb(150,146,138);}"
        )
        self.input.returnPressed.connect(self.send)

        self.btn_send = QPushButton("发送", self)
        self.btn_send.setGeometry(246, 8, 44, 30)
        self.btn_send.setStyleSheet(
            "QPushButton{background:rgb(0,47,167);color:white;border:none;"
            "border-radius:8px;font-size:12px;}"
            "QPushButton:hover{background:rgb(20,67,187);}"
        )
        self.btn_send.clicked.connect(self.on_send_clicked)

        # 可见关闭按钮：复用 closeEvent 的“最小化到托盘 / 退出”逻辑
        self.btn_close = QPushButton("×", self)
        self.btn_close.setGeometry(294, 8, 22, 24)
        self.btn_close.setToolTip("关闭（最小化到托盘或退出）")
        self.btn_close.setStyleSheet(
            "QPushButton{background:transparent;color:rgb(120,116,108);border:none;"
            "border-radius:6px;font-size:15px;font-weight:bold;}"
            "QPushButton:hover{background:rgba(220,70,70,28);color:rgb(190,50,50);}"
        )
        self.btn_close.clicked.connect(self.close)

        # 确认不再使用顶部按钮，改为弹出模态确认框（见 on_result）
        self.set_mode_input(True)
        self.setAcceptDrops(True)
        self._log_lines = []
        self.log_dlg = None
        self._queue = []
        self._queue_results = []
        self._queue_total = 0
        self._queue_busy = False  # 队列是否仍在执行/等待某条补充
        self._executing = False   # 是否有任务正在 runner 中执行（停止键可用）
        self._pomodoro_until = None
        self._report_date = ""
        self._last_request = ""
        self._last_ok_request = ""

        # ---- 托盘 ----
        self.tray = QSystemTrayIcon(QIcon(str(PET_PNG)), self)
        menu = QMenu()
        menu.addAction("显示 / 隐藏", self.toggle_visible)
        menu.addAction("聚焦输入", self.focus_input)
        menu.addSeparator()
        menu.addAction("查看记忆…", self.open_memory)
        menu.addAction("任务历史…", self.open_history)
        menu.addAction("定时任务…", self.open_schedule)
        menu.addAction("今日统计…", self.open_stats)
        menu.addAction("我的指令…", self.open_snippets)
        menu.addAction("运行日志…", self.open_log)
        menu.addAction("提醒我…", self.add_reminder)
        menu.addAction("番茄钟（25分钟）", self.start_pomodoro)
        menu.addAction("资料问答…", self.open_kb)
        menu.addAction("把刚才的操作存为宏…", self.save_macro)
        menu.addAction("我的宏…", self.open_macros)
        menu.addAction("屏幕识别…", self.see_screen)
        menu.addAction("看图点击…", self.click_by_vision)
        menu.addAction("语音输入…", self.on_voice)
        menu.addAction("管理后台…", self.open_dashboard)
        menu.addAction("关于…", self.open_about)
        menu.addAction("设置…", self.open_settings)
        menu.addSeparator()
        menu.addAction("退出", QApplication.instance().quit)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self.on_tray_activated)
        self.tray.show()

        # ---- 全局热键 ----
        self.hotkey = GlobalHotkey(parent=self)
        self.hotkey.triggered.connect(self.on_hotkey)
        self.hotkey.register_failed.connect(
            lambda msg: self.say(msg))
        self._apply_hotkey()

        # ---- 定时任务：每分钟检查一次，到点提醒并预填指令 ----
        self.sched_timer = QTimer(self)
        self.sched_timer.timeout.connect(self._check_schedule)
        self.sched_timer.start(60000)
        self._last_active = time.monotonic()
        self._idle_timer = QTimer(self)
        self._idle_timer.timeout.connect(self._check_idle)
        self._idle_timer.start(2000)
        apply_autostart(bool(config.load_llm_config().get("autostart", False)))

        # ---- 初始位置：屏幕右下角 ----
        geo = QApplication.primaryScreen().availableGeometry()
        self.move(geo.right() - CW - 28, geo.bottom() - CH - 28)

        import datetime
        _h = datetime.datetime.now().hour
        _greet = ("早上好" if 5 <= _h < 12 else "中午好" if 12 <= _h < 14
                  else "下午好" if 14 <= _h < 18 else "晚上好")
        cfg = config.load_llm_config()
        if cfg:
            self.say(f"{_greet}，我是会干活的桌面宠物，有什么吩咐？\n"
                     "（按 Ctrl+Alt+P 可随时呼出我）")
        else:
            self.say("首次使用：右键我选「设置」，填入你的 API Key；\n"
                     "不填也能用，会进入离线演示模式。")

    # ================= 状态动画 =================
    ACTION_CN = {
        "create_folder": "新建文件夹",
        "move_files": "整理 / 移动文件",
        "rename_files": "批量重命名",
        "rename_file": "重命名",
        "copy_files": "复制文件",
        "fill_excel": "填写表格",
        "generate_document": "生成文档",
        "write_text_file": "写入文本文件",
        "clipboard_set": "复制到剪贴板",
        "launch_app": "启动应用",
        "organize_files": "智能整理文件夹",
        "find_files": "查找文件",
        "batch_rename": "批量改名",
        "search_papers": "检索论文",
        "analyze_paper": "分析论文",
        "lock_screen": "锁屏",
        "shutdown_timer": "定时关机",
        "screenshot": "截图",
        "empty_recycle_bin": "清空回收站",
        "open_folder": "打开文件夹",
        "create_shortcut": "创建快捷方式",
        "read_text_file": "读取文本",
        "read_excel_summary": "读取表格",
        "copy_to_desktop": "复制到桌面",
        "read_clipboard": "读取剪贴板",
        "web_search": "网页搜索",
        "search_train": "查火车票",
        "search_hotel": "查酒店",
        "system_status": "查看系统状态",
        "todo_add": "添加待办",
        "todo_list": "查看待办",
        "todo_done": "完成待办",
        "text_stats": "统计文本",
        "text_polish": "文本处理",
        "image_resize": "批量缩放图片",
        "image_convert": "批量转换图片",
    }

    def set_emotion(self, emo, settle_ms=0):
        """切换情绪（动画由 PetCharacter 按状态实时计算）；
        settle_ms 毫秒后自动回到待机。"""
        self.emotion = emo
        self.pet.set_state(emo)
        if settle_ms > 0:
            QTimer.singleShot(
                settle_ms,
                lambda: self.set_emotion(IDLE) if self.emotion == emo else None)

    @Slot(object)
    def on_event(self, evt):
        name, p = evt
        emo = emotion_for_event(name)
        if emo is not None:
            if name == "step_retry":
                self.pet.shake(after=lambda: self.pet.set_state(WORKING))
            elif name == "replanning":
                self.pet.shake(after=lambda: self.pet.set_state(THINKING))
            elif name == "rollback_started":
                self.set_emotion(SAD)
                self.pet.shake()
            else:
                self.set_emotion(emo)
        if name == "run_started":
            self.say(f"好，开始干活，一共 {p.get('total')} 步。")
        elif name == "step_started":
            cn = self.ACTION_CN.get(p.get("action"), p.get("action", ""))
            self.say(f"第 {p.get('index')} 步：{cn}…")
        elif name == "step_retry":
            self.say(f"第 {p.get('index')} 步没成功，正在重试（第 {p.get('attempt')} 次）…")
        elif name == "step_succeeded":
            self.say(f"第 {p.get('index')} 步完成。")
            self.pet.punch()
        elif name == "step_skipped":
            self.say(f"第 {p.get('index')} 步不用做了：{p.get('detail', '')}")
        elif name == "step_failed":
            self.say(f"第 {p.get('index')} 步没成功。")
        elif name == "replanning":
            self.say("这步没成功，我换个办法再试试…")
        elif name == "replanned":
            self.say("换好办法了，继续。")
        elif name == "rollback_started":
            self.say("没全部成功，我正在撤销已经做的操作…")
        elif name == "rollback_finished":
            self.say("已撤销，恢复到执行前的状态。")
        elif name == "info":
            self.say(p.get("message", ""))

    # ================= 交互 =================
    def set_mode_input(self, is_input=True):
        self.input.setVisible(is_input)
        self.btn_send.setVisible(is_input)

    def focus_input(self):
        self.showNormal()
        self.set_mode_input(True)
        self.input.setFocus()

    def force_activate(self):
        """到点提醒等场景：把桌宠强制提到前台并聚焦输入框。

        定时回调由进程内 QTimer 触发，此时前台通常是其他程序；仅调用
        Qt 的 activateWindow() 会被 Windows 前台锁拦截（任务栏只闪烁）。
        这里先做常规显示/激活，再用 AttachThreadInput 把本线程输入队列
        附加到当前前台线程后调用 SetForegroundWindow，绕过该限制。
        任何 Win32 异常都不得影响定时/提醒主流程。
        """
        self.show()
        self.showNormal()
        self.set_mode_input(True)
        self.raise_()
        self.activateWindow()
        if sys.platform == "win32":
            try:
                import ctypes
                from ctypes import wintypes

                user32 = ctypes.windll.user32
                kernel32 = ctypes.windll.kernel32
                hwnd = wintypes.HWND(int(self.winId()))

                user32.GetForegroundWindow.restype = wintypes.HWND
                user32.GetWindowThreadProcessId.argtypes = [
                    wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
                user32.GetWindowThreadProcessId.restype = wintypes.DWORD
                user32.AttachThreadInput.argtypes = [
                    wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
                user32.AttachThreadInput.restype = wintypes.BOOL
                user32.AllowSetForegroundWindow.argtypes = [wintypes.DWORD]
                user32.AllowSetForegroundWindow.restype = wintypes.BOOL
                user32.BringWindowToTop.argtypes = [wintypes.HWND]
                user32.BringWindowToTop.restype = wintypes.BOOL
                user32.SetForegroundWindow.argtypes = [wintypes.HWND]
                user32.SetForegroundWindow.restype = wintypes.BOOL
                user32.SetActiveWindow.argtypes = [wintypes.HWND]
                user32.SetActiveWindow.restype = wintypes.HWND

                # ASFW_ANY = -1：允许任意进程接管前台（非前台进程调用可能
                # 无效，但与 AttachThreadInput 组合无副作用）。
                user32.AllowSetForegroundWindow(0xFFFFFFFF)

                fg = user32.GetForegroundWindow()
                cur_tid = kernel32.GetCurrentThreadId()
                fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
                attached = False
                if fg_tid and fg_tid != cur_tid:
                    attached = bool(
                        user32.AttachThreadInput(cur_tid, fg_tid, True))
                try:
                    user32.BringWindowToTop(hwnd)
                    user32.SetForegroundWindow(hwnd)
                    user32.SetActiveWindow(hwnd)
                finally:
                    if attached:
                        user32.AttachThreadInput(cur_tid, fg_tid, False)
            except Exception:
                pass
        try:
            self.input.setFocus()
        except Exception:
            pass

    def say(self, text):
        self.bubble.setText(text)
        self.bubble.show()
        self._log(text)
        speaker.speak(text)
        # 说话 / 播报期间让角色有轻微点头节奏，按文本长度估算时长
        self.pet.set_speaking(True)
        ms = min(8000, max(1400, len(text or "") * 150))
        QTimer.singleShot(ms, lambda: self.pet.set_speaking(False))

    def _log(self, text):
        line = time.strftime("%H:%M:%S ") + (text or "").replace("\n", " ")
        self._log_lines.append(line)
        if self.log_dlg is not None:
            self.log_dlg._view.append(line)

    def open_log(self):
        if self.log_dlg is None:
            dlg = QDialog(self)
            dlg.setWindowTitle("运行日志")
            dlg.resize(480, 360)
            view = QTextEdit(dlg)
            view.setReadOnly(True)
            lay = QVBoxLayout(dlg)
            lay.addWidget(view)
            view.setPlainText("\n".join(self._log_lines[-500:]))
            dlg._view = view
            dlg.finished.connect(lambda *_: setattr(self, "log_dlg", None))
            self.log_dlg = dlg
        self.log_dlg.showNormal()
        self.log_dlg.raise_()
        self.log_dlg.activateWindow()

    def _notify(self, title, msg, ok=True):
        try:
            icon = QSystemTrayIcon.Information if ok else QSystemTrayIcon.Warning
            self.tray.showMessage(title, msg, icon, 3500)
        except Exception:
            pass

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.input.setText(" ".join('"%s"' % p for p in paths))
            self.say("已拖入 %d 个文件/文件夹，接着说要我对它做什么。" % len(paths))
            self.input.setFocus()

    def send(self):
        self._touch()
        text = self.input.text().strip()
        if not text:
            return
        self.input.clear()
        # 显式兼容 Windows 换行、U+0085(NEL)、U+2028/U+2029 等单行输入框里
        # 可能出现的行分隔（自动化脚本常用 U+0085 模拟“一次输入多条”）。
        lines = config.split_instruction_lines(text)
        if not lines:
            return
        if len(lines) > 1:
            self._queue = lines[1:]
            self._queue_results = []
            self._queue_total = len(lines)
            self._queue_busy = True
            self.say("收到 %d 条指令，我排队依次做。" % self._queue_total)
        elif not self._queue_busy:
            # 队列空闲时的一条全新手动指令：清掉可能残留的旧队列计数，
            # 避免上一轮异常中断后误报“队列全部处理完”。
            self._queue = []
            self._queue_results = []
            self._queue_total = 0
        first = lines[0]
        source = "语音" if self._pending_voice else "文本"
        self._pending_voice = False
        # 文本情绪感知：下一轮对话注入共情语气；回复阶段呈现对应表情
        self._user_emo = detect_user_emotion(first)
        if self.agent is not None and self._user_emo.get("tone"):
            self.agent.set_chat_tone(self._user_emo["tone"])
        self.set_emotion(THINKING)
        self.say("思考中…")
        self._last_request = first
        self.ask.emit(first, source)

    def confirm(self, approved):
        self._touch()
        self.say("正在执行…" if approved else "已取消本次执行。")
        if approved:
            self.pet.nod()
            self._set_executing(True)
        else:
            self.pet.wave_no()
        self.approve.emit(approved)

    def on_send_clicked(self):
        """发送键点击：任务执行中该键用作“停止”，其余情况等同发送。"""
        if self._executing:
            self.stop_task()
        else:
            self.send()

    def _set_executing(self, running: bool):
        """切换发送/停止键的文字与配色（回车发送行为保持不变）。"""
        self._executing = bool(running)
        if running:
            self.btn_send.setText("停止")
            self.btn_send.setStyleSheet(
                "QPushButton{background:rgb(190,60,60);color:white;border:none;"
                "border-radius:8px;font-size:12px;}"
                "QPushButton:hover{background:rgb(212,76,76);}"
            )
        else:
            self.btn_send.setText("发送")
            self.btn_send.setStyleSheet(
                "QPushButton{background:rgb(0,47,167);color:white;border:none;"
                "border-radius:8px;font-size:12px;}"
                "QPushButton:hover{background:rgb(20,67,187);}"
            )

    def stop_task(self):
        """停止当前任务并丢弃尚未执行的排队指令。

        协作式取消：信号在当前动作结束后的步骤/重试边界生效；正在阻塞的
        单个桌面动作（点击、WPS COM、网络）无法被瞬间强杀。
        """
        # 清空排队指令与计数，避免当前任务结束后 _queue_advance 自动推进下一条。
        self._queue = []
        self._queue_results = []
        self._queue_total = 0
        agent = getattr(self, "agent", None)
        stopped = bool(
            agent is not None and hasattr(agent, "cancel_current_task")
            and agent.cancel_current_task()
        )
        if stopped:
            self.say("正在停止…当前动作结束后就会停下，排队的后续指令已清空。")
        else:
            # 未进入步骤执行（规划中/等待确认）或任务刚好结束：仅复位界面。
            self._queue_busy = False
            self._set_executing(False)
            self.say("当前没有正在执行的操作，已清空排队指令。")

    @Slot(object)
    def on_result(self, resp):
        t = resp.get("type")
        # 进入执行后只有收到终态才把“停止”键恢复为“发送”。
        if t in ("task_result", "task_stopped", "task_canceled", "error"):
            self._set_executing(False)
        if t == "confirm_required":
            self.set_emotion(WAITING)
            preview = resp.get("preview", "")
            self.say("我准备好执行计划了，请在弹出的窗口确认。")
            # 模态确认框：强制前台提示，确保用户知道“现在需要确认”，并显示完整计划
            box = QMessageBox(self)
            box.setWindowTitle("请确认执行")
            box.setIcon(QMessageBox.Icon.Question)
            qtext = "我将执行以下操作：\n\n" + preview
            if resp.get("warning"):
                qtext = "⚠️ " + resp["warning"] + "\n\n" + qtext
            if resp.get("memory_used"):
                qtext += "\n\n（已结合你之前的习惯）"
            box.setText(qtext)
            box.setStandardButtons(
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            box.button(QMessageBox.StandardButton.Yes).setText("确认执行")
            box.button(QMessageBox.StandardButton.No).setText("取消")
            self.confirm(box.exec() == QMessageBox.StandardButton.Yes)
        elif t == "task_result":
            self.set_mode_input(True)
            self._record_result(resp)
            detail_txt = self._result_details(resp)
            if resp.get("success"):
                self._last_ok_request = self._last_request
                n = len(resp.get("results", []))
                sk = resp.get("skipped_count", 0)
                self.set_emotion(HAPPY, 3000)
                if n - sk >= 2:
                    self.pet.excited()
                else:
                    self.pet.hop()
                cons = resp.get("consolidated") or {}
                saved = int(cons.get("saved", 0) or 0)
                reinforced = int(cons.get("reinforced", 0) or 0)
                memo = ""
                if saved or reinforced:
                    memo = f" 同时记住了 {saved} 条新习惯、强化 {reinforced} 条已有记忆。"
                if sk:
                    self.say(f"搞定！{n - sk} 步已完成，另有 {sk} 步无需操作自动跳过（已达成或没有可处理的内容）。" + memo)
                else:
                    self.say(f"搞定！{n} 步全部执行成功。" + memo)
                # 明确的完成结果框：论文结果用可滚动宽框，其余用标准弹窗。
                # 队列中后面还有指令时不弹模态框，避免阻塞/与下一条确认框叠加，
                # 仅用气泡和系统通知反馈，最后一条再给完整弹窗。
                if not self._queue:
                    if self._is_paper_result(resp):
                        self.show_paper_dialog(
                            self._paper_dialog_title(resp), detail_txt, resp)
                    else:
                        QMessageBox.information(
                            self, "执行完成", "已完成以下操作：\n\n" + detail_txt)
            else:
                self.set_emotion(SAD, 4500)
                self.pet.shake()
                fn = resp.get("failed_count", 0)
                rb_err = resp.get("rollback_errors") or []
                base = ("有 %d 步没成功。" % fn) if fn else "任务没跑完。"
                if rb_err:
                    msg = base + "已尽力回滚，但有 %d 处未能完全恢复，请检查相关文件。" % len(rb_err)
                else:
                    msg = base + "已把改动的操作全部撤销，恢复到执行前状态。"
                self.say(msg)
                if not self._queue:
                    # 失败用警告框强提示，附每步明细；队列中间条改为非阻塞推进
                    QMessageBox.warning(
                        self, "执行未完成", msg + "\n\n执行明细：\n" + detail_txt)
            ok = bool(resp.get("success"))
            n = len(resp.get("results", []))
            sk = resp.get("skipped_count", 0)
            body = "全部成功（%d 步）" % (n - sk) if ok else "有 %d 步未成功" % resp.get("failed_count", 0)
            self._notify("搞定" if ok else "没跑成", body, ok)
            self._queue_advance(ok)
        elif t in ("task_stopped", "task_canceled", "error"):
            # 用户主动停止 / 取消 / 执行异常都是当前指令的终态：结束等待并推进队列，
            # 否则 _queue_total 会一直残留，后续无关任务被误报成“队列完成”。
            # task_stopped 的已完成步骤保留、不回滚，message 由 Agent 给出。
            self.set_mode_input(True)
            self.set_emotion(IDLE)
            msg = resp.get("message") or resp.get("reply") or "本次操作已结束。"
            if resp.get("warning"):
                msg = resp["warning"] + "\n" + msg
            self.say(msg)
            self._queue_advance(False)
        elif t == "need_info":
            self.set_emotion(WAITING)
            question = resp.get("question", "需要再补充一点信息。")
            if resp.get("warning"):
                question = resp["warning"] + "\n" + question
            self.say(question)
            self.set_mode_input(True)
            self.input.setFocus()
        else:
            ue = getattr(self, "_user_emo", {}) or {}
            uemo = ue.get("emotion")
            if uemo in (SAD, HAPPY):
                self.set_emotion(uemo, 2800)
            else:
                self.set_emotion(IDLE)
            self.say(resp.get("reply") or resp.get("message") or "")
            self.set_mode_input(True)
            self._user_emo = {}
            # 队列模式下，若某条既没进入确认也没进入执行（被识别成闲聊等），
            # 按“未成功”推进，避免队列停在半路；普通单条对话不受影响。
            if self._queue_busy and self._queue_total and t != "confirm_required":
                self._queue_advance(False)
        # 桌宠心情回写本轮情绪快照（与用户情绪双轨保存）
        if self.agent is not None:
            self.agent.record_pet_emotion(self.emotion)

    # ================= 拖动 / 菜单 =================
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._drag_offset = (
                e.globalPosition().toPoint() - self.frameGeometry().topLeft()
            )

    def mouseMoveEvent(self, e):
        if self._drag_offset is not None and e.buttons() & Qt.LeftButton:
            self.move(e.globalPosition().toPoint() - self._drag_offset)

    def mouseReleaseEvent(self, e):
        self._drag_offset = None

    def mouseDoubleClickEvent(self, e):
        self.focus_input()

    def contextMenuEvent(self, e):
        self._touch()
        menu = QMenu(self)
        menu.addAction("聚焦输入", self.focus_input)
        menu.addAction("显示 / 隐藏", self.toggle_visible)
        menu.addSeparator()
        menu.addAction("查看记忆…", self.open_memory)
        menu.addAction("任务历史…", self.open_history)
        menu.addAction("定时任务…", self.open_schedule)
        menu.addAction("今日统计…", self.open_stats)
        menu.addAction("我的指令…", self.open_snippets)
        menu.addAction("运行日志…", self.open_log)
        menu.addAction("提醒我…", self.add_reminder)
        menu.addAction("番茄钟（25分钟）", self.start_pomodoro)
        menu.addAction("资料问答…", self.open_kb)
        menu.addAction("把刚才的操作存为宏…", self.save_macro)
        menu.addAction("我的宏…", self.open_macros)
        menu.addAction("屏幕识别…", self.see_screen)
        menu.addAction("看图点击…", self.click_by_vision)
        menu.addAction("语音输入…", self.on_voice)
        menu.addAction("管理后台…", self.open_dashboard)
        menu.addAction("关于…", self.open_about)
        menu.addAction("设置…", self.open_settings)
        menu.addSeparator()
        menu.addAction("退出", QApplication.instance().quit)
        menu.exec(e.globalPos())

    def closeEvent(self, e):
        data = config.load_llm_config()
        if data.get("minimize_to_tray") and self.tray is not None \
                and self.tray.isVisible():
            e.ignore()
            self.hide()
            self.say("我在系统托盘待命，右键托盘图标可退出。")
            return
        e.accept()

    def toggle_visible(self):
        self.focus_input() if self.isHidden() else self.hide()

    def on_tray_activated(self, reason):
        if reason == QSystemTrayIcon.Trigger:
            self.toggle_visible()

    # ================= 记忆 / 设置与全局热键 =================
    def open_about(self):
        cfg = config.load_llm_config()
        QMessageBox.about(
            self, "关于 Working Pet（会干活的桌宠）",
            f"<b>自然语言驱动的桌面自动化助手</b><br>"
            f"版本：{config.VERSION}<br>"
            f"模型：{cfg.get('model','未配置')}<br>"
            f"<br>说一句自然语言，我帮你整理文件、填表格、"
            f"压缩解压、查重、打开网页，并在出错时自我纠错、安全回滚。")

    def _result_details(self, resp):
        """把每步执行报告整理成可读明细，用于结果对话框。"""
        mark = {"ok": "[完成]", "skipped": "[跳过]", "failed": "[失败]"}
        lines = []
        for r in resp.get("results", []):
            lines.append(mark.get(r.get("status"), "[?]") + " "
                         + str(r.get("detail", "")))
        return "\n".join(lines)

    # ---- 论文结果专用：可滚动、宽幅对话框，避免长报告/候选列表被截断 ----
    _PAPER_ACTIONS = {"search_papers", "analyze_paper"}

    def _is_paper_result(self, resp):
        return any(r.get("action") in self._PAPER_ACTIONS
                   for r in resp.get("results", []))

    def _paper_dialog_title(self, resp):
        for r in resp.get("results", []):
            if r.get("action") == "search_papers":
                return "论文检索结果"
            if r.get("action") == "analyze_paper":
                return "论文分析报告"
        return "论文结果"

    def _paper_result(self, resp, action):
        for r in resp.get("results", []):
            if r.get("action") == action:
                return r
        return None

    def show_paper_dialog(self, title, body, resp=None):
        resp = resp or {}
        dlg = QDialog(self)
        dlg.setWindowTitle(title)
        layout = QVBoxLayout(dlg)

        search_r = self._paper_result(resp, "search_papers")
        analyze_r = self._paper_result(resp, "analyze_paper")

        # 检索结果：候选列表可点选（单击选中 + 按钮 / 双击直接分析）
        if search_r and search_r.get("papers"):
            papers = search_r["papers"]
            tip = QLabel("点击选中一篇，再点「分析选中论文」；双击可直接分析：")
            layout.addWidget(tip)
            lst = QListWidget()
            for i, p in enumerate(papers, start=1):
                authors = "、".join(p.get("authors", [])[:3])
                year = p.get("year", "")
                label = f"{i}. {p.get('title', '')}"
                meta = "，".join(x for x in (authors, str(year) if year else "") if x)
                if meta:
                    label += f"（{meta}）"
                item = QListWidgetItem(label)
                item.setData(Qt.ItemDataRole.UserRole, i)
                lst.addItem(item)
            layout.addWidget(lst)

            def analyze_selected():
                item = lst.currentItem()
                if item is None:
                    QMessageBox.information(dlg, "提示", "请先在列表里选一篇论文。")
                    return
                idx = item.data(Qt.ItemDataRole.UserRole)
                dlg.accept()
                self.ask.emit(f"分析第 {idx} 篇", "文本")

            lst.itemDoubleClicked.connect(lambda _: analyze_selected())
            bar = QHBoxLayout()
            btn_analyze = QPushButton("分析选中论文")
            btn_analyze.clicked.connect(analyze_selected)
            btn_close = QPushButton("关闭")
            btn_close.clicked.connect(dlg.accept)
            bar.addWidget(btn_analyze)
            bar.addWidget(btn_close)
            layout.addLayout(bar)
            dlg.resize(760, 520)
            dlg.exec()
            return

        # 分析报告：只读文本 + 导出按钮
        view = QTextEdit()
        view.setReadOnly(True)
        view.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        view.setPlainText(body)
        layout.addWidget(view)

        bar = QHBoxLayout()
        if analyze_r and analyze_r.get("analysis"):
            btn_export = QPushButton("导出为文本")
            btn_export.clicked.connect(lambda: self._export_paper_report(analyze_r))
            bar.addWidget(btn_export)
        btn_close = QPushButton("关闭")
        btn_close.clicked.connect(dlg.accept)
        bar.addWidget(btn_close)
        layout.addLayout(bar)
        dlg.resize(760, 520)
        dlg.exec()

    def _export_paper_report(self, result):
        import re
        import datetime
        title = str(result.get("paper_title") or "论文分析报告")
        analysis = str(result.get("analysis") or "")
        safe = re.sub(r'[\\/:*?"<>|\r\n]+', "_", title).strip() or "论文分析报告"
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M")
        default_name = f"{safe}_{stamp}.txt"
        start_dir = str(config.PLACES.get("下载", config.WORK_ROOT))
        path, _ = QFileDialog.getSaveFileName(
            self, "导出论文分析报告", str(Path(start_dir) / default_name),
            "文本文件 (*.txt)")
        if not path:
            return
        header = (f"论文标题：{title}\n"
                  f"导出时间：{datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n\n")
        try:
            Path(path).write_text(header + analysis, encoding="utf-8")
            QMessageBox.information(self, "导出成功", f"报告已保存到：\n{path}")
        except OSError as e:
            QMessageBox.warning(self, "导出失败", f"写入文件失败：{e}")

    def _record_result(self, resp):
        import json as _json, datetime as _dt
        try:
            d = Path(config.DATA_DIR)
            d.mkdir(parents=True, exist_ok=True)
            f = d / "stats.json"
            data = _json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
            today = _dt.date.today().isoformat()
            day = data.setdefault(today, {"tasks": 0, "ok": 0, "skipped": 0, "failed": 0})
            day["tasks"] += 1
            n = len(resp.get("results", []))
            sk = resp.get("skipped_count", 0)
            fn = resp.get("failed_count", 0)
            day["ok"] += max(0, n - sk) if resp.get("success") else 0
            day["skipped"] += sk
            day["failed"] += fn
            f.write_text(_json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass

    def open_stats(self):
        import json as _json, datetime as _dt
        try:
            f = Path(config.DATA_DIR) / "stats.json"
            data = _json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
        except Exception:
            data = {}
        today = _dt.date.today().isoformat()
        day = data.get(today, {"tasks": 0, "ok": 0, "skipped": 0, "failed": 0})
        lines = [
            "今天（%s）：" % today,
            "完成任务 %d 个" % day["tasks"],
            "成功 %d 步，自动跳过 %d 步，失败 %d 步" % (day["ok"], day["skipped"], day["failed"]),
        ]
        # 恒定展示近 7 天（含今天）区块：即使没有记录也显示占位，
        # 避免自动化/用户在新数据目录下看不到“近几天”板块。
        lines.append("")
        lines.extend(config.recent_stats_lines(data, today))
        QMessageBox.about(self, "今日干活统计", "<br>".join(lines))

    def on_voice(self):
        if not stt.available():
            self.say("语音输入未就绪：" + stt.reason_if_unavailable() + "，请直接用文字输入。")
            return
        self.say("请对着麦克风说一句指令…")
        self._vw = VoiceWorker(self)
        self._vw.done.connect(self._on_voice_done)
        self._vw.start()

    def _on_voice_done(self, res):
        ok, text = res
        if ok:
            self.input.setText(text)
            self._pending_voice = True
            self.say(f"识别到：{text}（确认后回车发送）")
            self.focus_input()
        else:
            self.say(text)

    def open_schedule(self):
        ScheduleDialog(self).exec()

    def open_snippets(self):
        dlg = SnippetDialog(current_text=self.input.text(), parent=self)
        dlg.exec()
        txt = dlg.chosen_text()
        if txt:
            self.set_mode_input(True)
            self.input.setText(txt)
            self.send()

    def _queue_advance(self, ok: bool):
        """记录当前条结果并推进队列；全部结束时汇总并清理队列状态。

        非队列任务（_queue_total==0）调用本方法只会确保 busy 复位，不弹汇总。
        """
        if not self._queue_total:
            self._queue_busy = False
            return
        self._queue_results.append(bool(ok))
        if self._queue:
            QTimer.singleShot(400, self._run_next)
            return
        total = self._queue_total
        done = sum(1 for x in self._queue_results if x)
        self.say("队列全部处理完：共 %d 条，成功 %d 条。" % (total, done))
        self._notify("队列完成", "%d/%d 成功" % (done, total), done == total)
        self._queue = []
        self._queue_total = 0
        self._queue_results = []
        self._queue_busy = False

    def _run_next(self):
        if not self._queue:
            self._queue_busy = False
            return
        nxt = self._queue.pop(0)
        self.set_emotion(THINKING)
        self.say("队列还剩 %d 条，继续：%s" % (len(self._queue), nxt))
        self.ask.emit(nxt, "文本")

    def _macros_path(self):
        import json
        d = Path(config.DATA_DIR)
        d.mkdir(parents=True, exist_ok=True)
        return d / "macros.json"

    def _load_macros(self):
        import json
        f = self._macros_path()
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def save_macro(self):
        from PySide6.QtWidgets import QInputDialog
        if not self._last_ok_request:
            self.say("还没有成功完成的操作可以存成宏。")
            return
        name, ok = QInputDialog.getText(self, "存为宏", "给这个操作起个名字：")
        if not ok or not name.strip():
            return
        import json
        macros = self._load_macros()
        macros[name.strip()] = self._last_ok_request
        self._macros_path().write_text(
            json.dumps(macros, ensure_ascii=False, indent=2), encoding="utf-8")
        self.say("已存为宏：%s，以后在“我的宏”里一键回放。" % name.strip())

    def open_macros(self):
        from PySide6.QtWidgets import QInputDialog
        macros = self._load_macros()
        if not macros:
            self.say("还没有保存任何宏，先成功跑一次再存。")
            return
        name, ok = QInputDialog.getItem(
            self, "我的宏", "选择要回放的操作：", list(macros.keys()), 0, False)
        if ok and name in macros:
            request = macros[name]
            self.say("回放宏：%s" % name)
            self._last_request = request
            self.set_emotion(THINKING)
            self.ask.emit(request, "文本")

    def see_screen(self):
        self.say("我看一下屏幕…")
        self._vis_thread = QThread(self)
        self._vis_worker = _KBWorker(vision.describe_screen)
        self._vis_worker.moveToThread(self._vis_thread)
        self._vis_thread.started.connect(self._vis_worker.run)
        self._vis_worker.done.connect(self._on_see)
        self._vis_thread.start()

    def _on_see(self, text):
        self._vis_thread.quit()
        self.say(text)
        QMessageBox.about(self, "屏幕识别结果", text)

    def click_by_vision(self):
        from PySide6.QtWidgets import QInputDialog
        target, ok = QInputDialog.getText(
            self, "看图点击", "你想点哪个元素？如：确定按钮")
        if not ok or not target.strip():
            return
        self.say("正在屏幕上找：%s" % target.strip())
        self._vis_thread2 = QThread(self)
        self._vis_worker2 = _KBWorker(lambda: vision.locate(target.strip()))
        self._vis_worker2.moveToThread(self._vis_thread2)
        self._vis_thread2.started.connect(self._vis_worker2.run)
        self._vis_worker2.done.connect(self._on_locate)
        self._vis_thread2.start()

    def _on_locate(self, result):
        self._vis_thread2.quit()
        point, info = result
        if point is None:
            self.say(info)
            QMessageBox.warning(self, "看图点击", info)
            return
        x, y = point
        ans = QMessageBox.question(
            self, "确认点击",
            "找到：%s\n坐标（%d, %d），是否点击？" % (info, x, y))
        if ans == QMessageBox.StandardButton.Yes:
            import pyautogui
            pyautogui.click(x=x, y=y)
            self.say("已点击：%s" % info)

    def open_kb(self):
        from PySide6.QtWidgets import QFileDialog
        folder = QFileDialog.getExistingDirectory(self, "选择资料文件夹")
        if not folder:
            return
        self.say("正在读取并建立资料索引…")
        self._kb_thread = QThread(self)
        self._kb_worker = _KBWorker(lambda: knowledge_base.build_index(folder))
        self._kb_worker.moveToThread(self._kb_thread)
        self._kb_thread.started.connect(self._kb_worker.run)
        self._kb_worker.done.connect(self._on_kb_indexed)
        self._kb_thread.start()

    def _on_kb_indexed(self, count):
        from PySide6.QtWidgets import QInputDialog
        self._kb_thread.quit()
        self.say("索引建好，共 %d 个片段。请输入你的问题。" % count)
        q, ok = QInputDialog.getText(self, "资料问答", "你想查什么？")
        if not ok or not q.strip():
            return
        self._kb_thread2 = QThread(self)
        self._kb_worker2 = _KBWorker(
            lambda: knowledge_base.answer(q.strip(), self.agent.llm))
        self._kb_worker2.moveToThread(self._kb_thread2)
        self._kb_thread2.started.connect(self._kb_worker2.run)
        self._kb_worker2.done.connect(self._on_kb_answer)
        self._kb_thread2.start()

    def _on_kb_answer(self, text):
        self._kb_thread2.quit()
        self.say(text)
        QMessageBox.about(self, "资料问答结果", text)

    def add_reminder(self):
        from PySide6.QtWidgets import QInputDialog
        import re
        raw, ok = QInputDialog.getText(
            self, "提醒事项",
            "格式如 15:00 喝水；每日重复在时间后加“每”，如 09:00 每 站起来活动：")
        if not ok or not raw.strip():
            return
        parts = raw.strip().split(None, 1)
        if parts and re.fullmatch(r"\d{1,2}:\d{2}", parts[0]) and len(parts) > 1:
            hhmm, rest = parts[0], parts[1].strip()
            repeat = rest.startswith("每")
            text = rest[1:].strip() if repeat else rest
            reminder_store.add_reminder(hhmm, text, repeat)
            self.say("好，%s 提醒你：%s" % (hhmm, text))
        else:
            self.say("没认出时间，请用 HH:MM 开头，例如 15:00 喝水。")

    def start_pomodoro(self):
        self._pomodoro_until = time.monotonic() + 25 * 60
        self.say("番茄钟开始，专注 25 分钟，到点我叫你休息。")

    def _check_reminders(self):
        hhmm = time.strftime("%H:%M")
        for it in reminder_store.due_now(hhmm):
            self.say("提醒：" + it.get("text", ""))
            self._notify("提醒事项", it.get("text", ""), True)
        for t in todo_store.due_items():
            self.say("待办到期：" + t.get("content", ""))
            self._notify("待办到期", t.get("content", ""), True)
        if self._pomodoro_until is not None and time.monotonic() >= self._pomodoro_until:
            self._pomodoro_until = None
            self.say("番茄钟结束，休息 5 分钟吧。")
            self._notify("番茄钟", "25 分钟到了，休息一下。", True)

    def _check_daily_report(self):
        target = config.load_llm_config().get("daily_report_time", "17:30")
        if time.strftime("%H:%M") != target or self._report_date == time.strftime("%Y-%m-%d"):
            return
        self._report_date = time.strftime("%Y-%m-%d")
        import json as _json, datetime as _dt
        f = Path(config.DATA_DIR) / "stats.json"
        data = _json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
        day = data.get(_dt.date.today().isoformat(),
                       {"tasks": 0, "ok": 0, "skipped": 0, "failed": 0})
        summary = "今天完成 %d 个任务，成功 %d 步、跳过 %d 步、失败 %d 步。" % (
            day["tasks"], day["ok"], day["skipped"], day["failed"])
        self.say("今日小结：" + summary)
        self._notify("今日小结", summary, day["failed"] == 0)

    def _touch(self):
        self._last_active = time.monotonic()

    def _check_idle(self):
        now = time.monotonic()
        if now - self._last_active < 30:
            return
        if getattr(self.pet, "_fx", None) is not None:
            return
        if self.pet.state in (WORKING, THINKING, WAITING):
            return
        self.pet.yawn()
        self._touch()

    def _check_schedule(self):
        self._check_reminders()
        self._check_daily_report()
        try:
            due = schedule_store.due_jobs()
        except Exception:
            return
        for j in due:
            txt = j.get("text", "")
            if not txt:
                continue
            self.say(f"到点啦：{txt}\n确认无误后回车执行。")
            self.input.setText(txt)
            # 与全局热键一致地把桌宠提到前台，避免被当前窗口挡住；
            # 仅预填文本，不自动提交，仍需用户回车确认。
            self.force_activate()

    def open_memory(self):
        if self.agent is None or self.agent.memory is None:
            self.say("记忆模块未启用。")
            return
        dlg = MemoryDialog(self.agent, self)
        dlg.exec()

    def open_history(self):
        if self.agent is None or self.agent.memory is None:
            self.say("记忆模块未启用。")
            return

        def _rerun(request):
            # 重新走一遍 规划→预览→确认→执行 闭环，仍有人在回路确认
            self.showNormal()
            self.set_mode_input(True)
            self.input.setText(request)
            self.raise_()
            self.activateWindow()
            self.pet.set_state(THINKING)
            self.say("好，按这条指令重新规划…")
            self.ask.emit(request, "文本")

        dlg = TaskHistoryDialog(self.agent, self, on_rerun=_rerun)
        dlg.exec()

    def open_settings(self):
        dlg = SettingsDialog(self)
        if dlg.exec():
            data = dlg.values()
            # 热重载大模型配置
            if self.agent is not None:
                client = self.agent.reload_llm()
                if client.use_mock:
                    self.say("设置已保存，当前为离线演示模式。")
                else:
                    self.say("设置已保存，已连接大模型，可以下指令了。")
            # 语音播报开关与语速
            speaker.set_enabled(bool(data.get('tts_enabled', False)))
            speaker.set_rate(int(data.get('tts_rate', 0) or 0))
            # 重新注册热键
            self._apply_hotkey(data)
            apply_autostart(bool(data.get('autostart', False)))

    def open_dashboard(self):
        try:
            url = web_dashboard.start_dashboard(self.agent, open_browser=True)
            self.say("管理后台已在浏览器打开：" + url)
        except Exception as e:  # noqa: BLE001
            self.say("管理后台启动失败：" + str(e))

    def _apply_hotkey(self, data=None):
        if data is None:
            data = config.load_llm_config()
        self.hotkey.unregister()
        if not data.get("hotkey_enabled", True):
            return
        mods = _HK_MODS.get(data.get("hotkey_mods", "Ctrl + Alt"),
                            MOD_CONTROL | MOD_ALT)
        vk = VK_CODES.get(data.get("hotkey_key", "P"), VK_CODES["P"])
        self.hotkey.register(mods, vk)

    def on_hotkey(self):
        """全局热键：隐藏时呼出并聚焦，可见时隐藏（toggle）。"""
        if self.isHidden():
            self.focus_input()
            self.raise_()
            self.activateWindow()
        else:
            self.hide()


def main():
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setFont(QFont("微软雅黑", 10))

    listener = CallbackListener()
    agent = DesktopAgent(listener=listener)

    thread = QThread()
    worker = AgentWorker(agent)
    worker.moveToThread(thread)
    listener._cb = lambda name, p: worker.event.emit((name, p))

    win = PetWindow(agent=agent)
    win.ask.connect(worker.do_receive)
    win.approve.connect(worker.do_proceed)
    worker.got.connect(win.on_result)
    worker.event.connect(win.on_event)

    thread.start()
    win.show()
    code = app.exec()
    win.hotkey.unregister()
    thread.quit()
    thread.wait(3000)
    sys.exit(code)


if __name__ == "__main__":
    main()
