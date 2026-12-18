# -*- coding: utf-8 -*-
"""常用指令收藏夹：把一句话指令存成模板，双击即可再次执行。

数据存在 agent_data/snippets.json，纯本地、不联网。
"""
import json
from pathlib import Path

from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLineEdit, QPushButton,
    QListWidget, QListWidgetItem, QLabel,
)

import workingpet.core.config as config
_ID_ROLE = 0x0100


def _file() -> Path:
    d = Path(config.DATA_DIR)
    d.mkdir(parents=True, exist_ok=True)
    return d / "snippets.json"


def load_snippets():
    f = _file()
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _save_all(lst):
    _file().write_text(
        json.dumps(lst, ensure_ascii=False, indent=2), encoding="utf-8")


class SnippetDialog(QDialog):
    def __init__(self, current_text: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle("我的常用指令")
        self.resize(500, 340)
        self._chosen = None

        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("双击一条直接执行；可把当前输入框里的话存成模板。"))

        self._list = QListWidget()
        self._list.itemDoubleClicked.connect(self._on_run)
        lay.addWidget(self._list)

        row = QHBoxLayout()
        self._new = QLineEdit()
        self._new.setPlaceholderText("新指令，如：整理下载文件夹并按类型归类")
        if current_text.strip():
            self._new.setText(current_text.strip())
        add = QPushButton("保存")
        row.addWidget(self._new, 1)
        row.addWidget(add)
        lay.addLayout(row)

        row2 = QHBoxLayout()
        rm = QPushButton("删除选中")
        run = QPushButton("执行选中")
        row2.addWidget(rm)
        row2.addWidget(run)
        row2.addStretch(1)
        lay.addLayout(row2)

        add.clicked.connect(self._add)
        rm.clicked.connect(self._remove)
        run.clicked.connect(lambda: self._on_run(self._list.currentItem()))

        self._reload()

    def _reload(self):
        self._list.clear()
        for i, t in enumerate(load_snippets()):
            it = QListWidgetItem(t)
            it.setData(_ID_ROLE, i)
            self._list.addItem(it)

    def _add(self):
        t = self._new.text().strip()
        if not t:
            return
        lst = load_snippets()
        lst.append(t)
        _save_all(lst)
        self._new.clear()
        self._reload()

    def _remove(self):
        it = self._list.currentItem()
        if not it:
            return
        lst = load_snippets()
        idx = it.data(_ID_ROLE)
        if isinstance(idx, int) and 0 <= idx < len(lst):
            lst.pop(idx)
            _save_all(lst)
            self._reload()

    def _on_run(self, it):
        if not it:
            return
        self._chosen = it.text()
        self.accept()

    def chosen_text(self):
        return self._chosen
