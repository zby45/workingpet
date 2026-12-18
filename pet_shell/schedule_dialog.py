# -*- coding: utf-8 -*-
"""定时任务管理对话框：列出 / 添加 / 删除到点提醒任务。"""
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLineEdit, QPushButton,
    QListWidget, QListWidgetItem, QLabel, QComboBox,
)

import workingpet.storage.schedule_store as schedule_store
_ID_ROLE = 0x0100
_WD_ROLE = 0x0101

# 下拉项 -> weekdays（None=每天）
_WD_OPTIONS = [
    ("每天", []),
    ("工作日(周一至五)", [0, 1, 2, 3, 4]),
    ("周末", [5, 6]),
    ("每周一", [0]),
    ("每周二", [1]),
    ("每周三", [2]),
    ("每周四", [3]),
    ("每周五", [4]),
    ("每周六", [5]),
    ("每周日", [6]),
]
_WD_LABEL = {
    (): "每天", (0, 1, 2, 3, 4): "工作日", (5, 6): "周末",
    (0,): "周一", (1,): "周二", (2,): "周三", (3,): "周四",
    (4,): "周五", (5,): "周六", (6,): "周日",
}


class ScheduleDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("定时任务（到点提醒，回车后才执行）")
        self.resize(520, 340)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("到点会把指令预填到输入框，你确认后回车执行（不会自动跑）。"))

        self._list = QListWidget()
        lay.addWidget(self._list)

        row = QHBoxLayout()
        self._time = QLineEdit()
        self._time.setPlaceholderText("时间 如 09:30")
        self._time.setMaximumWidth(90)
        self._wd = QComboBox()
        for label, _ in _WD_OPTIONS:
            self._wd.addItem(label)
        self._text = QLineEdit()
        self._text.setPlaceholderText("到点指令，如：整理下载文件夹")
        add = QPushButton("添加")
        row.addWidget(self._time)
        row.addWidget(self._wd)
        row.addWidget(self._text, 1)
        row.addWidget(add)
        lay.addLayout(row)

        rm = QPushButton("删除选中")
        lay.addWidget(rm)

        add.clicked.connect(self._add)
        rm.clicked.connect(self._remove)
        self._reload()

    def _reload(self):
        self._list.clear()
        for j in schedule_store.load():
            wd = tuple(sorted(j.get("weekdays") or []))
            label = _WD_LABEL.get(wd, "自定义")
            it = QListWidgetItem(f"[{j.get('time','?')}][{label}]  {j.get('text','')}")
            it.setData(_ID_ROLE, j.get("id"))
            self._list.addItem(it)

    def _add(self):
        t = self._time.text().strip()
        txt = self._text.text().strip()
        if not (len(t) == 5 and t[2] == ":" and t[:2].isdigit() and t[3:].isdigit()):
            self._time.setPlaceholderText("时间格式不对，如 09:30")
            return
        if not txt:
            return
        weekdays = _WD_OPTIONS[self._wd.currentIndex()][1]
        schedule_store.add_job(t, txt, weekdays)
        self._time.clear()
        self._text.clear()
        self._reload()

    def _remove(self):
        it = self._list.currentItem()
        if not it:
            return
        jid = it.data(_ID_ROLE)
        if jid:
            schedule_store.remove_job(jid)
        else:
            schedule_store.remove_at(self._list.row(it))
        self._reload()
