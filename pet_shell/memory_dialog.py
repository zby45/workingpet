# -*- coding: utf-8 -*-
"""记忆查看窗口：展示长期记忆，支持按分类筛选、选中遗忘。

数据直接从 DesktopAgent.list_memory() / forget_by_ids() 读取，
均为本地 SQLite 短事务，可在 UI 主线程直接调用。
"""
from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QBrush
from PySide6.QtWidgets import (
    QDialog, QLabel, QPushButton, QCheckBox, QComboBox, QLineEdit, QTextEdit,
    QVBoxLayout, QHBoxLayout, QTableWidget, QTableWidgetItem, QHeaderView,
    QAbstractItemView, QWidget, QTabWidget, QFormLayout,
)


def _fmt_time(ts: float) -> str:
    try:
        return datetime.fromtimestamp(float(ts)).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return "-"


class MemoryDialog(QDialog):
    """长期记忆查看 / 遗忘窗口。"""

    def __init__(self, agent, parent=None):
        super().__init__(parent)
        self.agent = agent
        self.setWindowTitle("我的记忆")
        self.resize(620, 460)
        self._facts = []  # 当前表格展示的 fact dict（含 id）
        self._build_ui()
        self.reload()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)

        tabs = QTabWidget()
        root.addWidget(tabs)

        # ---- Tab 1：长期记忆 ----
        page = QWidget()
        pv = QVBoxLayout(page)
        pv.setContentsMargins(6, 6, 6, 6)
        pv.setSpacing(8)

        top = QHBoxLayout()
        self.lbl_count = QLabel("共 0 条")
        self.lbl_count.setStyleSheet("font-size:12px;color:rgb(60,60,60);")
        top.addWidget(self.lbl_count)
        top.addSpacing(12)
        top.addWidget(QLabel("分类："))
        self.cmb_cat = QComboBox()
        self.cmb_cat.addItem("全部")
        self.cmb_cat.currentIndexChanged.connect(self._fill_table)
        top.addWidget(self.cmb_cat)
        top.addSpacing(8)
        self.edt_search = QLineEdit()
        self.edt_search.setPlaceholderText("搜索记忆内容…")
        self.edt_search.setClearButtonEnabled(True)
        self.edt_search.textChanged.connect(self._fill_table)
        top.addWidget(self.edt_search, 1)
        pv.addLayout(top)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["记忆内容", "分类", "重要度", "命中", "最近命中"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.Stretch)
        for col in (1, 2, 3, 4):
            hdr.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        self.table.setColumnWidth(1, 80)
        pv.addWidget(self.table, 1)

        bar = QHBoxLayout()
        self.chk_show_forgotten = QCheckBox("显示已遗忘的记忆")
        self.chk_show_forgotten.toggled.connect(self.reload)
        bar.addWidget(self.chk_show_forgotten)
        bar.addStretch(1)
        self.btn_edit = QPushButton("编辑选中")
        self.btn_edit.clicked.connect(self._edit_selected)
        self.btn_forget = QPushButton("遗忘选中")
        self.btn_forget.clicked.connect(self._forget_selected)
        self.btn_refresh = QPushButton("刷新")
        self.btn_refresh.clicked.connect(self.reload)
        self.btn_close = QPushButton("关闭")
        self.btn_close.clicked.connect(self.accept)
        for b in (self.btn_edit, self.btn_forget, self.btn_refresh, self.btn_close):
            b.setMinimumWidth(78)
            bar.addWidget(b)
        pv.addLayout(bar)

        self.lbl_hint = QLabel("")
        self.lbl_hint.setStyleSheet("font-size:10.5px;color:rgb(130,126,118);")
        self.lbl_hint.setWordWrap(True)
        pv.addWidget(self.lbl_hint)
        tabs.addTab(page, "长期记忆")

        # ---- Tab 2：最近召回（本次对话命中的记忆条目与来源） ----
        page2 = QWidget()
        p2v = QVBoxLayout(page2)
        p2v.setContentsMargins(6, 6, 6, 6)
        p2v.setSpacing(8)
        self.recall_table = QTableWidget(0, 4)
        self.recall_table.setHorizontalHeaderLabels(
            ["召回的记忆", "分类", "来源", "命中次数"])
        self.recall_table.verticalHeader().setVisible(False)
        self.recall_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.recall_table.setAlternatingRowColors(True)
        rh = self.recall_table.horizontalHeader()
        rh.setSectionResizeMode(0, QHeaderView.Stretch)
        for col in (1, 2, 3):
            rh.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        p2v.addWidget(self.recall_table, 1)
        self.recall_hint = QLabel("")
        self.recall_hint.setStyleSheet("font-size:10.5px;color:rgb(130,126,118);")
        self.recall_hint.setWordWrap(True)
        p2v.addWidget(self.recall_hint)
        tabs.addTab(page2, "最近召回")

        # ---- Tab 3：情绪快照（用户情绪 / 桌宠心情双轨） ----
        page3 = QWidget()
        p3v = QVBoxLayout(page3)
        p3v.setContentsMargins(6, 6, 6, 6)
        p3v.setSpacing(8)
        self.emo_table = QTableWidget(0, 5)
        self.emo_table.setHorizontalHeaderLabels(
            ["时间", "来源", "用户情绪", "桌宠心情", "快照内容"])
        self.emo_table.verticalHeader().setVisible(False)
        self.emo_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.emo_table.setAlternatingRowColors(True)
        eh = self.emo_table.horizontalHeader()
        eh.setSectionResizeMode(4, QHeaderView.Stretch)
        for col in (0, 1, 2, 3):
            eh.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        p3v.addWidget(self.emo_table, 1)
        self.emo_hint = QLabel("")
        self.emo_hint.setStyleSheet("font-size:10.5px;color:rgb(130,126,118);")
        self.emo_hint.setWordWrap(True)
        p3v.addWidget(self.emo_hint)
        tabs.addTab(page3, "情绪快照")

    # ================= 数据 =================
    def reload(self):
        """从 Agent 重新读取记忆并刷新分类下拉与表格。"""
        active_only = not self.chk_show_forgotten.isChecked()
        self._facts = self.agent.list_memory(active_only=active_only)

        cats = sorted({f.get("category", "事实") for f in self._facts})
        cur = self.cmb_cat.currentText()
        self.cmb_cat.blockSignals(True)
        self.cmb_cat.clear()
        self.cmb_cat.addItem("全部")
        self.cmb_cat.addItems(cats)
        if cur in ["全部"] + cats:
            self.cmb_cat.setCurrentText(cur)
        self.cmb_cat.blockSignals(False)

        self._fill_table()
        self._fill_recall()
        self._fill_emotion()

    def _fill_recall(self):
        recalled = getattr(self.agent, "last_recalled", []) or []
        self.recall_table.setRowCount(0)
        for f in recalled:
            r = self.recall_table.rowCount()
            self.recall_table.insertRow(r)
            vals = [
                str(f.get("content", "")),
                str(f.get("category", "事实")),
                str(f.get("source", "")),
                str(f.get("hits", 0)),
            ]
            for c, v in enumerate(vals):
                item = QTableWidgetItem(v)
                if c in (1, 2, 3):
                    item.setTextAlignment(Qt.AlignCenter)
                self.recall_table.setItem(r, c, item)
        if recalled:
            self.recall_hint.setText("最近一轮对话命中的长期记忆，可看到每条的分类与来源。")
        else:
            self.recall_hint.setText("本轮对话还没有召回长期记忆；聊过或记住的习惯会出现在这里。")

    def _fill_emotion(self):
        logs = self.agent.list_emotion_logs() if hasattr(self.agent, "list_emotion_logs") else []
        self.emo_table.setRowCount(0)
        for log in logs:
            r = self.emo_table.rowCount()
            self.emo_table.insertRow(r)
            label = log.get("user_label", "") or log.get("user_kind", "")
            vals = [
                _fmt_time(log.get("created_at", 0)),
                str(log.get("source", "")),
                str(label),
                str(log.get("pet_emotion", "")),
                str(log.get("snapshot", "")),
            ]
            for c, v in enumerate(vals):
                item = QTableWidgetItem(v)
                if c in (0, 1, 2, 3):
                    item.setTextAlignment(Qt.AlignCenter)
                self.emo_table.setItem(r, c, item)
        if logs:
            self.emo_hint.setText("用户情绪与桌宠心情分开记录，便于回看每轮互动的状态。")
        else:
            self.emo_hint.setText("还没有情绪快照；当你表达明显情绪（开心、难过、着急等）时会自动记录。")

    def _fill_table(self):
        cat = self.cmb_cat.currentText()
        kw = self.edt_search.text().strip().lower()
        rows = [
            f for f in self._facts
            if (cat == "全部" or f.get("category", "事实") == cat)
            and (not kw or kw in str(f.get("content", "")).lower())
        ]

        self.table.setRowCount(0)
        for f in rows:
            r = self.table.rowCount()
            self.table.insertRow(r)
            active = bool(f.get("active", 1))
            vals = [
                str(f.get("content", "")),
                str(f.get("category", "事实")),
                str(f.get("importance", 1)),
                str(f.get("hits", 0)),
                _fmt_time(f.get("last_hit_at", 0)),
            ]
            for c, v in enumerate(vals):
                item = QTableWidgetItem(v)
                item.setData(Qt.UserRole, f.get("id"))
                if c in (1, 2, 3, 4):
                    item.setTextAlignment(Qt.AlignCenter)
                if not active:
                    item.setForeground(QBrush(QColor(170, 166, 158)))
                    fnt = item.font()
                    fnt.setStrikeOut(True)
                    item.setFont(fnt)
                self.table.setItem(r, c, item)

        n_active = sum(1 for f in self._facts if f.get("active", 1))
        n_forgot = len(self._facts) - n_active
        tail = f"，已遗忘 {n_forgot} 条" if self.chk_show_forgotten.isChecked() else ""
        self.lbl_count.setText(f"有效 {n_active} 条{tail}")
        if not self._facts:
            self.lbl_hint.setText(
                "还没有长期记忆。使用中我会自动记住你的习惯（比如常用文件夹），"
                "也可以直接对我说「记住：……」。")
        else:
            self.lbl_hint.setText(
                "选中一行或多行后点「遗忘选中」，我就不会再用这些信息；"
                "遗忘只是停用，数据仍保留在本地。")

    def _forget_selected(self):
        rows = sorted({idx.row() for idx in self.table.selectedIndexes()})
        if not rows:
            self.lbl_hint.setText("请先在表格里选中要遗忘的记忆（可按住 Ctrl 多选）。")
            return
        ids = []
        for r in rows:
            item = self.table.item(r, 0)
            if item is not None:
                ids.append(item.data(Qt.UserRole))
        ids = [i for i in ids if i is not None]
        n = self.agent.forget_by_ids(ids)
        self.reload()
        self.lbl_hint.setText(f"已遗忘 {n} 条记忆。")

    def _edit_selected(self):
        rows = sorted({idx.row() for idx in self.table.selectedIndexes()})
        if not rows:
            self.lbl_hint.setText("请先在表格里选中要修改的一条记忆。")
            return
        item = self.table.item(rows[0], 0)
        if item is None:
            return
        fact_id = item.data(Qt.UserRole)
        fact = next((f for f in self._facts if f.get("id") == fact_id), None)
        if fact is None:
            self.lbl_hint.setText("未找到选中的记忆，请先刷新。")
            return
        dlg = EditFactDialog(fact, self)
        if dlg.exec() != QDialog.Accepted:
            return
        content, category, importance = dlg.values()
        if not content:
            self.lbl_hint.setText("记忆内容不能为空，未保存。")
            return
        ok = self.agent.update_fact(fact_id, content, category, importance)
        self.reload()
        self.lbl_hint.setText("已更新这条记忆。" if ok else "保存失败，内容未改动。")


class EditFactDialog(QDialog):
    """单条长期记忆的纠错编辑小弹窗：内容 / 分类 / 重要度。"""

    CATEGORIES = ["事实", "习惯", "偏好", "经历"]
    IMP_LABEL = {0: "普通", 1: "一般", 2: "重要"}

    def __init__(self, fact: dict, parent=None):
        super().__init__(parent)
        self.fact = fact
        self.setWindowTitle("编辑记忆")
        form = QFormLayout(self)

        self.edt = QTextEdit()
        self.edt.setPlainText(str(fact.get("content", "")))
        self.edt.setMaximumHeight(90)
        form.addRow("记忆内容", self.edt)

        self.cmb_cat = QComboBox()
        cats = list(dict.fromkeys(self.CATEGORIES + [str(fact.get("category", "事实"))]))
        self.cmb_cat.addItems(cats)
        self.cmb_cat.setCurrentText(str(fact.get("category", "事实")))
        form.addRow("分类", self.cmb_cat)

        self.cmb_imp = QComboBox()
        for k, v in self.IMP_LABEL.items():
            self.cmb_imp.addItem(v, k)
        imp = int(fact.get("importance", 1))
        self.cmb_imp.setCurrentIndex(min(max(imp, 0), 2))
        form.addRow("重要度", self.cmb_imp)

        btns = QHBoxLayout()
        btn_ok = QPushButton("保存")
        btn_ok.clicked.connect(self.accept)
        btn_cancel = QPushButton("取消")
        btn_cancel.clicked.connect(self.reject)
        btns.addStretch(1)
        btns.addWidget(btn_ok)
        btns.addWidget(btn_cancel)
        form.addRow(btns)

    def values(self):
        return (self.edt.toPlainText().strip(),
                self.cmb_cat.currentText(),
                int(self.cmb_imp.currentData()))
