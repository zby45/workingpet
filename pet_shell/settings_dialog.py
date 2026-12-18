# -*- coding: utf-8 -*-
"""设置面板：API 接入、全局热键、工作区信息。

保存时写入 llm_config.json（UTF-8），并把结果回传给主窗口，
由主窗口负责 agent.reload_llm() 与热键重注册。
"""
from pathlib import Path

from PySide6.QtCore import Qt, QObject, QThread, Signal, Slot
from PySide6.QtWidgets import (
    QDialog, QLabel, QLineEdit, QPushButton, QCheckBox, QComboBox, QSpinBox,
    QVBoxLayout, QFormLayout, QHBoxLayout, QWidget, QGroupBox, QTextEdit,
)

import workingpet.core.config as config
from workingpet.brain.llm_client import DEFAULT_PERSONA
from hotkey import VK_CODES

# 服务商预设：显示名 -> (base_url, model)
PRESETS = {
    "DeepSeek": ("https://api.deepseek.com", "deepseek-chat"),
    "豆包（火山方舟）": ("https://ark.cn-beijing.volces.com/api/v3",
                  "doubao-seed-1.6-plus"),
    "通义千问": ("https://dashscope.aliyuncs.com/compatible-mode/v1",
              "qwen-plus"),
    "本地 Ollama": ("http://127.0.0.1:11434/v1", "qwen3.5:4b"),
    "自定义": ("", ""),
}


class _ConnTester(QObject):
    """后台线程测试 API 连通性，避免卡住界面。"""
    done = Signal(bool, str)

    def __init__(self, base_url, api_key, model):
        super().__init__()
        self._base = base_url
        self._key = api_key
        self._model = model

    @Slot()
    def run(self):
        try:
            from workingpet.brain.llm_http import chat_completions
            text = chat_completions(
                base_url=self._base, api_key=self._key, model=self._model,
                messages=[{"role": "user", "content": "ping，回复两个字：在的"}],
                temperature=0, max_tokens=10)
            self.done.emit(True, f"连接成功，模型回复：{(text or '（空）').strip()}")
        except Exception as e:  # noqa: BLE001
            msg = str(e)
            if len(msg) > 200:
                msg = msg[:200] + "…"
            self.done.emit(False, f"连接失败：{msg}")


class SettingsDialog(QDialog):
    """模态设置窗口。values() 返回保存后的配置 dict。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("设置")
        self.setFixedWidth(460)
        self._tester_thread = None
        self._tester = None
        self._build_ui()
        self._load_current()

    # ================= 界面 =================
    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)

        # ---- 大模型接入 ----
        box_llm = QGroupBox("大模型接入（OpenAI 兼容接口）")
        form = QFormLayout(box_llm)
        form.setLabelAlignment(Qt.AlignRight)
        form.setSpacing(8)

        self.cmb_preset = QComboBox()
        self.cmb_preset.addItems(list(PRESETS.keys()))
        self.cmb_preset.currentTextChanged.connect(self._on_preset_changed)
        form.addRow("服务商：", self.cmb_preset)

        self.edt_base = QLineEdit()
        self.edt_base.setPlaceholderText("https://api.deepseek.com")
        form.addRow("Base URL：", self.edt_base)

        key_row = QWidget()
        kh = QHBoxLayout(key_row)
        kh.setContentsMargins(0, 0, 0, 0)
        self.edt_key = QLineEdit()
        self.edt_key.setEchoMode(QLineEdit.Password)
        self.edt_key.setPlaceholderText("sk-...")
        self.chk_show = QCheckBox("显示")
        self.chk_show.toggled.connect(
            lambda on: self.edt_key.setEchoMode(
                QLineEdit.Normal if on else QLineEdit.Password))
        kh.addWidget(self.edt_key)
        kh.addWidget(self.chk_show)
        form.addRow("API Key：", key_row)

        self.edt_model = QLineEdit()
        self.edt_model.setPlaceholderText("deepseek-chat")
        form.addRow("模型名：", self.edt_model)

        test_row = QWidget()
        th = QHBoxLayout(test_row)
        th.setContentsMargins(0, 0, 0, 0)
        self.btn_test = QPushButton("测试连接")
        self.btn_test.clicked.connect(self._test_connection)
        self.lbl_test = QLabel("")
        self.lbl_test.setWordWrap(True)
        self.lbl_test.setStyleSheet("font-size:11px;color:rgb(90,90,90);")
        th.addWidget(self.btn_test)
        th.addWidget(self.lbl_test, 1)
        form.addRow("", test_row)

        hint = QLabel("提示：Key 只保存在本程序目录的 llm_config.json 中，不上传其他地方。\n"
                      "留空 Key 保存后将进入离线演示模式。")
        hint.setStyleSheet("font-size:10.5px;color:rgb(130,126,118);")
        form.addRow(hint)
        root.addWidget(box_llm)

        # ---- 全局热键 ----
        box_hk = QGroupBox("全局热键")
        hk = QHBoxLayout(box_hk)
        self.chk_hotkey = QCheckBox("启用全局热键")
        self.cmb_hkmod = QComboBox()
        self.cmb_hkmod.addItems(["Ctrl + Alt", "Ctrl + Shift", "Alt + Shift"])
        self.cmb_hkkey = QComboBox()
        self.cmb_hkkey.addItems([k for k in VK_CODES.keys()])
        hk.addWidget(self.chk_hotkey)
        hk.addSpacing(8)
        hk.addWidget(self.cmb_hkmod)
        hk.addWidget(QLabel("+"))
        hk.addWidget(self.cmb_hkkey)
        hk.addStretch(1)
        root.addWidget(box_hk)

        # ---- 唤醒词（关键词兜底） ----
        box_wake = QGroupBox("唤醒词")
        wl = QHBoxLayout(box_wake)
        self.chk_wake = QCheckBox("启用唤醒词")
        self.edt_wake_word = QLineEdit()
        self.edt_wake_word.setPlaceholderText("小助")
        self.edt_wake_word.setMaximumWidth(160)
        wl.addWidget(self.chk_wake)
        wl.addSpacing(8)
        wl.addWidget(QLabel("唤醒词："))
        wl.addWidget(self.edt_wake_word)
        wl.addStretch(1)
        root.addWidget(box_wake)

        # ---- 拟人化：语音播报 + 角色人设 ----
        box_voice = QGroupBox("拟人化")
        vl = QVBoxLayout(box_voice)
        self.chk_tts = QCheckBox("开启语音播报（小宠物把状态念出来，离线可用）")
        vl.addWidget(self.chk_tts)

        vl.addWidget(QLabel("角色设定（人设 Prompt，留空恢复默认性格）："))
        self.edt_persona = QTextEdit()
        self.edt_persona.setPlaceholderText(DEFAULT_PERSONA)
        self.edt_persona.setMaximumHeight(96)
        vl.addWidget(self.edt_persona)

        voice_row = QHBoxLayout()
        voice_row.addWidget(QLabel("语速："))
        self.spn_rate = QSpinBox()
        self.spn_rate.setRange(-10, 10)
        self.spn_rate.setToolTip("负数偏慢、正数偏快，0 为正常语速")
        voice_row.addWidget(self.spn_rate)
        voice_row.addSpacing(14)
        voice_row.addWidget(QLabel("识别语言："))
        self.cmb_asr = QComboBox()
        self.cmb_asr.addItems(["zh-CN", "en-US"])
        voice_row.addWidget(self.cmb_asr)
        voice_row.addStretch(1)
        vl.addLayout(voice_row)

        pr = QHBoxLayout()
        self.btn_persona_default = QPushButton("恢复默认人设")
        self.btn_persona_default.clicked.connect(self._reset_persona)
        pr.addWidget(self.btn_persona_default)
        pr.addStretch(1)
        vl.addLayout(pr)
        root.addWidget(box_voice)

        # ---- 视觉识别（分环节可配，留空沿用主模型配置） ----
        box_vis = QGroupBox("屏幕视觉识别（可选覆盖）")
        vf = QFormLayout(box_vis)
        vf.setLabelAlignment(Qt.AlignRight)
        vf.setSpacing(8)
        self.edt_vision_model = QLineEdit()
        self.edt_vision_model.setPlaceholderText("deepseek-flash（留空用默认视觉模型）")
        vf.addRow("视觉模型：", self.edt_vision_model)
        self.edt_vision_base = QLineEdit()
        self.edt_vision_base.setPlaceholderText("留空则沿用上方主模型 Base URL")
        vf.addRow("覆盖 URL：", self.edt_vision_base)
        self.edt_vision_key = QLineEdit()
        self.edt_vision_key.setEchoMode(QLineEdit.Password)
        self.edt_vision_key.setPlaceholderText("留空则沿用上方主模型 Key")
        vf.addRow("覆盖 Key：", self.edt_vision_key)
        vhint = QLabel("视觉环节与对话环节分开配置；不填覆盖项时，视觉识别复用主模型的接入信息。")
        vhint.setStyleSheet("font-size:10.5px;color:rgb(130,126,118);")
        vf.addRow(vhint)
        root.addWidget(box_vis)

        # ---- 开机与托盘 ----
        box_run = QGroupBox("开机与托盘")
        rl = QVBoxLayout(box_run)
        self.chk_autostart = QCheckBox("开机随系统自动启动")
        self.chk_tray = QCheckBox("点关闭按钮时最小化到系统托盘（而非退出）")
        rl.addWidget(self.chk_autostart)
        rl.addWidget(self.chk_tray)
        root.addWidget(box_run)

        # ---- 工作区（只读） ----
        box_ws = QGroupBox("文件操作工作区（安全边界）")
        wl = QVBoxLayout(box_ws)
        self.lbl_work = QLabel(str(config.WORK_ROOT))
        self.lbl_work.setWordWrap(True)
        self.lbl_work.setStyleSheet(
            "font-size:11px;color:rgb(60,60,60);background:rgb(245,244,240);"
            "border:1px solid rgb(225,222,214);border-radius:6px;padding:6px;")
        self.lbl_work.setTextInteractionFlags(Qt.TextSelectableByMouse)
        wl.addWidget(self.lbl_work)
        w = QLabel("文件整理、新建文件等操作都限制在该目录内，系统关键目录会被拦截。")
        w.setStyleSheet("font-size:10.5px;color:rgb(130,126,118);")
        wl.addWidget(w)
        root.addWidget(box_ws)

        # ---- 底部按钮 ----
        bar = QHBoxLayout()
        self.lbl_status = QLabel("")
        self.lbl_status.setStyleSheet("font-size:11px;color:rgb(190,60,60);")
        bar.addWidget(self.lbl_status, 1)
        self.btn_save = QPushButton("保存")
        self.btn_save.setMinimumWidth(84)
        self.btn_save.clicked.connect(self._on_save)
        self.btn_cancel = QPushButton("取消")
        self.btn_cancel.setMinimumWidth(84)
        self.btn_cancel.clicked.connect(self.reject)
        bar.addWidget(self.btn_save)
        bar.addWidget(self.btn_cancel)
        root.addLayout(bar)

    def _load_current(self):
        """从 llm_config.json 读当前值填进表单。"""
        data = config.load_llm_config()
        self.edt_base.setText(data.get("base_url", ""))
        self.edt_key.setText(data.get("api_key", ""))
        self.edt_model.setText(data.get("model", ""))

        # 匹配服务商预设
        base = data.get("base_url", "")
        preset_hit = "自定义"
        for name, (u, _m) in PRESETS.items():
            if u and u == base:
                preset_hit = name
                break
        self.cmb_preset.setCurrentText(preset_hit)

        # 热键
        self.chk_hotkey.setChecked(bool(data.get("hotkey_enabled", True)))
        mods = data.get("hotkey_mods", "Ctrl + Alt")
        if mods in [self.cmb_hkmod.itemText(i) for i in range(self.cmb_hkmod.count())]:
            self.cmb_hkmod.setCurrentText(mods)
        key = data.get("hotkey_key", "P")
        if key in VK_CODES:
            self.cmb_hkkey.setCurrentText(key)

        self.chk_tts.setChecked(bool(data.get("tts_enabled", False)))
        self.edt_persona.setPlainText(data.get("persona", "") or "")
        self.spn_rate.setValue(int(data.get("tts_rate", 0) or 0))
        asr = data.get("asr_language", "zh-CN") or "zh-CN"
        self.cmb_asr.setCurrentText(asr if asr in ["zh-CN", "en-US"] else "zh-CN")
        self.edt_vision_model.setText(data.get("vision_model", ""))
        self.edt_vision_base.setText(data.get("vision_base_url", ""))
        self.edt_vision_key.setText(data.get("vision_api_key", ""))
        self.chk_autostart.setChecked(bool(data.get("autostart", False)))
        self.chk_tray.setChecked(bool(data.get("minimize_to_tray", False)))
        self.chk_wake.setChecked(bool(data.get("wake_enabled", False)))
        self.edt_wake_word.setText(data.get("wake_word", "") or "小助")

    # ================= 行为 =================
    def _on_preset_changed(self, name):
        url, model = PRESETS.get(name, ("", ""))
        if url:
            self.edt_base.setText(url)
        if model:
            self.edt_model.setText(model)

    def _reset_persona(self):
        self.edt_persona.setPlainText("")

    def _test_connection(self):
        base = self.edt_base.text().strip()
        key = self.edt_key.text().strip()
        model = self.edt_model.text().strip()
        if not base or not model:
            self.lbl_test.setText("请先填齐 Base URL 与模型名（本地 Ollama 可留空 Key）。")
            self.lbl_test.setStyleSheet("font-size:11px;color:rgb(190,60,60);")
            return
        self.btn_test.setEnabled(False)
        self.lbl_test.setStyleSheet("font-size:11px;color:rgb(90,90,90);")
        self.lbl_test.setText("正在测试，请稍候…")

        self._tester_thread = QThread(self)
        self._tester = _ConnTester(base, key, model)
        self._tester.moveToThread(self._tester_thread)
        self._tester_thread.started.connect(self._tester.run)
        self._tester.done.connect(self._on_test_done)
        self._tester.done.connect(self._tester_thread.quit)
        self._tester_thread.finished.connect(self._tester.deleteLater)
        self._tester_thread.start()

    @Slot(bool, str)
    def _on_test_done(self, ok, msg):
        self.btn_test.setEnabled(True)
        color = "rgb(40,140,70)" if ok else "rgb(190,60,60)"
        self.lbl_test.setStyleSheet(f"font-size:11px;color:{color};")
        self.lbl_test.setText(msg)
        if self._tester_thread is not None:
            self._tester_thread.wait(2000)
            self._tester_thread = None

    def _on_save(self):
        base = self.edt_base.text().strip()
        key = self.edt_key.text().strip()
        model = self.edt_model.text().strip()
        if (base and not model) or (model and not base and key):
            self.lbl_status.setText("Base URL 与模型名需同时填写。")
            return
        data = {
            "base_url": base,
            "api_key": key,
            "model": model or "deepseek-chat",
            "hotkey_enabled": self.chk_hotkey.isChecked(),
            "hotkey_mods": self.cmb_hkmod.currentText(),
            "hotkey_key": self.cmb_hkkey.currentText(),
            "tts_enabled": self.chk_tts.isChecked(),
            "tts_rate": self.spn_rate.value(),
            "asr_language": self.cmb_asr.currentText(),
            "persona": self.edt_persona.toPlainText().strip(),
            "vision_model": self.edt_vision_model.text().strip(),
            "vision_base_url": self.edt_vision_base.text().strip(),
            "vision_api_key": self.edt_vision_key.text().strip(),
            "autostart": self.chk_autostart.isChecked(),
            "minimize_to_tray": self.chk_tray.isChecked(),
            "wake_enabled": self.chk_wake.isChecked(),
            "wake_word": self.edt_wake_word.text().strip() or "小助",
        }
        config.save_llm_config(data)
        self.accept()

    def values(self) -> dict:
        return config.load_llm_config()
