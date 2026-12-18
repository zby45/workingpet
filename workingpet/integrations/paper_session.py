# -*- coding: utf-8 -*-
"""论文检索会话状态：保存最近一次检索候选，供"分析第 N 篇"跨轮次定位。

内存单例为主，同时落盘到 agent_data/paper_session.json，
这样程序重启后仍能恢复上一次的候选列表。写盘失败不阻断主流程。
"""
import json
import time
from typing import Dict, List, Optional

import workingpet.core.config as config
_SESSION_FILE = config.DATA_DIR / "paper_session.json"


class PaperSession:
    """保存最近一次检索的论文候选与检索元信息。"""

    def __init__(self) -> None:
        self.papers: List[Dict] = []
        self.keywords: str = ""
        self.source: str = ""
        self.updated_at: str = ""

    # ---------------- 写入 / 读取 ----------------

    def save(self, papers: List[Dict], keywords: str = "",
             source: str = "") -> None:
        self.papers = list(papers or [])
        self.keywords = keywords or ""
        self.source = source or ""
        self.updated_at = time.strftime("%Y-%m-%d %H:%M:%S")
        self._persist()

    def clear(self) -> None:
        self.papers = []
        self.keywords = ""
        self.source = ""
        self.updated_at = ""
        try:
            if _SESSION_FILE.exists():
                _SESSION_FILE.unlink()
        except OSError:
            pass

    def _persist(self) -> None:
        try:
            config.DATA_DIR.mkdir(parents=True, exist_ok=True)
            payload = {
                "papers": self.papers,
                "keywords": self.keywords,
                "source": self.source,
                "updated_at": self.updated_at,
            }
            _SESSION_FILE.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8")
        except OSError:
            # 落盘仅为增强能力，失败时内存状态仍可用
            pass

    def restore(self) -> bool:
        """从磁盘恢复上次会话；成功且有候选返回 True。"""
        try:
            if not _SESSION_FILE.is_file():
                return False
            data = json.loads(_SESSION_FILE.read_text(encoding="utf-8"))
            self.papers = list(data.get("papers", []) or [])
            self.keywords = data.get("keywords", "")
            self.source = data.get("source", "")
            self.updated_at = data.get("updated_at", "")
            return bool(self.papers)
        except (OSError, json.JSONDecodeError, ValueError):
            return False

    # ---------------- 定位 ----------------

    @property
    def count(self) -> int:
        return len(self.papers)

    def get_by_index(self, n: int) -> Optional[Dict]:
        """按 1-based 序号取论文；越界返回 None。"""
        try:
            idx = int(n)
        except (TypeError, ValueError):
            return None
        if idx < 1 or idx > len(self.papers):
            return None
        return self.papers[idx - 1]

    def get_by_id(self, paper_id: str) -> Optional[Dict]:
        pid = str(paper_id or "").strip()
        for p in self.papers:
            if str(p.get("paper_id")) == pid:
                return p
        return None


# 模块级单例：整个进程共享同一份检索会话
session = PaperSession()
