# -*- coding: utf-8 -*-
"""任务历史窗口：查看执行过的任务、状态与步骤，并支持一键重跑。

重跑不直接重放旧计划，而是把当时的原始自然语言指令重新交给 Agent
再走一遍「规划 → 预览 → 确认 → 执行」闭环，路径变化也能适应，
且执行前仍有人在回路确认。数据读本地 SQLite 短事务。
"""
from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QBrush
from PySide6.QtWidgets import (
    QDialog, QLabel, QPushButton, QComboBox, QLineEdit,
    QVBoxLayout, QHBoxLayout, QTableWidget, QTableWidgetItem, QHeaderView,
    QAbstractItemView, QTextEdit,
)

from workingpet.brain.schema import steps_to_text

STATUS_CN = {
    "success": ("成功", QColor(34, 139, 87)),
    "failed": ("失败", QColor(200, 60, 60)),
    "canceled": ("已取消", QColor(150, 146, 138)),
}


def _fmt_time(ts: float) -> str:
    try:
        return datetime.fromtimestamp(float(ts)).strftime("%m-%d %H:%M")
    except Exception:
        return "-"


class TaskHistoryDialog(QDialog):
    """任务历史查看 / 一键重跑窗口。

    on_rerun(request_text)：用户点「重新执行」时回调，由桌宠主窗口
    把原始指令送入 Agent 工作线程。
    """

    def __init__(self, agent, parent=None, on_rerun=None):
        super().__init__(parent)
        self.agent = agent
        self.on_rerun = on_rerun
        self.setWindowTitle("任务历史")
        self.resize(640, 520)
        self._tasks = []
        self._build_ui()
        self.reload()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)

        top = QHBoxLayout()
        self.lbl_count = QLabel("共 0 条")
        self.lbl_count.setStyleSheet("font-size:12px;color:rgb(60,60,60);")
        top.addWidget(self.lbl_count)
        top.addSpacing(12)
        top.addWidget(QLabel("状态："))
        self.cmb_status = QComboBox()
        self.cmb_status.addItems(["全部", "成功", "失败", "已取消"])
        self.cmb_status.currentIndexChanged.connect(self._fill_table)
        top.addWidget(self.cmb_status)
        top.addSpacing(8)
        self.edt_search = QLineEdit()
        self.edt_search.setPlaceholderText("搜索任务内容…")
        self.edt_search.setClearButtonEnabled(True)
        self.edt_search.textChanged.connect(self._fill_table)
        top.addWidget(self.edt_search, 1)
        root.addLayout(top)

        # 任务表
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["时间", "任务内容", "状态", "步数"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(1, QHeaderView.Stretch)
        hdr.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self.table.currentItemChanged.connect(self._show_detail)
        root.addWidget(self.table, 2)

        # 选中任务的步骤详情
        root.addWidget(QLabel("执行步骤："))
        self.detail = QTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setPlaceholderText("选中一条任务，这里显示当时规划的步骤。")
        self.detail.setStyleSheet(
            "QTextEdit{background:rgb(250,249,246);border:1px solid "
            "rgb(214,210,200);border-radius:8px;padding:6px;font-size:11.5px;}")
        root.addWidget(self.detail, 1)

        bar = QHBoxLayout()
        self.lbl_hint = QLabel("")
        self.lbl_hint.setStyleSheet("font-size:10.5px;color:rgb(130,126,118);")
        self.lbl_hint.setWordWrap(True)
        bar.addWidget(self.lbl_hint, 1)
        self.btn_rerun = QPushButton("重新执行此任务")
        self.btn_rerun.clicked.connect(self._rerun)
        self.btn_refresh = QPushButton("刷新")
        self.btn_refresh.clicked.connect(self.reload)
        self.btn_close = QPushButton("关闭")
        self.btn_close.clicked.connect(self.reject)
        for b in (self.btn_rerun, self.btn_refresh, self.btn_close):
            b.setMinimumWidth(96)
            bar.addWidget(b)
        root.addLayout(bar)

    # ================= 数据 =================
    def reload(self):
        self._tasks = self.agent.list_task_history(limit=100)
        self._fill_table()

    def _filtered(self):
        status_map = {"成功": "success", "失败": "failed", "已取消": "canceled"}
        st = self.cmb_status.currentText()
        want = status_map.get(st)
        kw = self.edt_search.text().strip().lower()
        out = []
        for t in self._tasks:
            if want and t.get("status") != want:
                continue
            req = str(t.get("request") or t.get("summary") or "")
            if kw and kw not in req.lower():
                continue
            out.append(t)
        return out

    def _fill_table(self):
        rows = self._filtered()
        self.table.setRowCount(0)
        for t in rows:
            r = self.table.rowCount()
            self.table.insertRow(r)
            n_steps = len((t.get("plan") or {}).get("steps", []))
            status = str(t.get("status", ""))
            cn, color = STATUS_CN.get(status, (status, QColor(80, 80, 80)))
            vals = [
                _fmt_time(t.get("created_at", 0)),
                str(t.get("request") or t.get("summary") or "(无内容)"),
                cn, str(n_steps),
            ]
            for c, v in enumerate(vals):
                item = QTableWidgetItem(v)
                item.setData(Qt.UserRole, t.get("id"))
                if c in (0, 2, 3):
                    item.setTextAlignment(Qt.AlignCenter)
                if c == 2:
                    item.setForeground(QBrush(color))
                self.table.setItem(r, c, item)
        self.lbl_count.setText(f"共 {len(rows)} 条"
                               + ("" if len(rows) == len(self._tasks)
                                  else f"（总计 {len(self._tasks)} 条）"))
        if not self._tasks:
            self.lbl_hint.setText("还没有执行过任务。确认执行过的任务会记录在这里，方便一键重跑。")
        else:
            self.lbl_hint.setText("选中一条任务可查看步骤；点「重新执行」会按原话重新规划，"
                                  "执行前仍会弹出确认。")
        self.detail.clear()

    def _current_task(self):
        row = self.table.currentRow()
        if row < 0:
            return None
        item = self.table.item(row, 0)
        if item is None:
            return None
        tid = item.data(Qt.UserRole)
        for t in self._tasks:
            if t.get("id") == tid:
                return t
        return None

    def _show_detail(self, *args):
        t = self._current_task()
        if not t:
            self.detail.clear()
            return
        plan = t.get("plan") or {}
        steps = plan.get("steps", [])
        if steps:
            try:
                self.detail.setText(steps_to_text(steps))
            except Exception:
                # 旧版本 / 异常历史数据参数不全时，降级展示原始结构，保证不崩
                import json
                self.detail.setText(json.dumps(steps, ensure_ascii=False, indent=2))
        else:
            self.detail.setText("（该任务没有留下执行步骤，可能在规划前就已结束。）")

    def _rerun(self):
        t = self._current_task()
        if not t:
            self.lbl_hint.setText("请先选中要重新执行的任务。")
            return
        request = str(t.get("request") or "").strip()
        if not request:
            self.lbl_hint.setText("这条任务没有记录原始指令，无法重跑。")
            return
        if self.on_rerun is not None:
            self.accept()
            self.on_rerun(request)
