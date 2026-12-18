# -*- coding: utf-8 -*-
"""记忆存储层：本地 SQLite，三库分离。

- messages：短期对话，滚动保留最近若干轮完整对话；
- facts：长期记忆（事实 / 偏好 / 路径 / 习惯），带重要性、命中次数与时间戳，
         「淡化」只降低召回概率，不物理删除；active=0 表示被用户主动遗忘；
- tasks：项目任务记录（任务卡、执行器、状态、计划与结果回执），与陪伴记忆隔离，
         避免工作记录污染日常上下文。

仅依赖标准库 sqlite3，无需显卡 / 外部服务。
"""
import json
import sqlite3
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import workingpet.core.config as config
def _norm(text: str) -> str:
    """归一化文本用于去重：去空白与常见标点、转小写。"""
    drop = " ，。,.、；;：:！!？?「」『』\"'（）()【】[]<>《》~…—-_\n\t\r"
    return "".join(ch for ch in (text or "").lower() if ch not in drop)


class MemoryStore:
    def __init__(self, db_path: Optional[Path] = None):
        path = Path(db_path) if db_path else config.MEMORY_DB
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = str(path)
        # check_same_thread=False：连接可能在 GUI 主线程创建、在 Agent 工作线程使用；
        # 实际读写都发生在单一工作线程，schema 初始化在启动前完成，无并发写。
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS facts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                content TEXT NOT NULL,
                norm TEXT NOT NULL,
                category TEXT DEFAULT '事实',
                importance INTEGER DEFAULT 1,
                source TEXT DEFAULT '',
                created_at REAL NOT NULL,
                last_hit_at REAL NOT NULL,
                hits INTEGER DEFAULT 0,
                active INTEGER DEFAULT 1
            );
            CREATE TABLE IF NOT EXISTS tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                summary TEXT,
                request TEXT,
                intent TEXT,
                executor TEXT,
                status TEXT,
                plan_json TEXT,
                result_json TEXT,
                created_at REAL NOT NULL,
                finished_at REAL
            );
            CREATE TABLE IF NOT EXISTS emotion_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at REAL NOT NULL,
                source TEXT DEFAULT '文本',
                user_kind TEXT DEFAULT '',
                user_label TEXT DEFAULT '',
                pet_emotion TEXT DEFAULT '',
                snapshot TEXT DEFAULT '',
                tone TEXT DEFAULT ''
            );
            """
        )
        self.conn.commit()

    # ---------------- 短期对话 ----------------
    def add_message(self, role: str, content: str) -> int:
        cur = self.conn.execute(
            "INSERT INTO messages(role, content, created_at) VALUES (?,?,?)",
            (role, content, time.time()),
        )
        self.conn.commit()
        return cur.lastrowid

    def recent_messages(self, limit: int = config.RECENT_MESSAGES_FOR_CHAT) -> List[Dict]:
        rows = self.conn.execute(
            "SELECT role, content FROM messages ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in reversed(rows)]

    def prune_messages(self, keep: int = config.RECENT_MESSAGES_KEEP) -> int:
        """只保留最近 keep 条，返回删除条数。"""
        total = self.conn.execute("SELECT COUNT(*) c FROM messages").fetchone()["c"]
        if total <= keep:
            return 0
        cutoff = self.conn.execute(
            "SELECT id FROM messages ORDER BY id DESC LIMIT 1 OFFSET ?", (keep,)
        ).fetchone()
        if cutoff is None:
            return 0
        cur = self.conn.execute("DELETE FROM messages WHERE id <= ?", (cutoff["id"],))
        self.conn.commit()
        return cur.rowcount

    # ---------------- 长期事实 / 偏好 ----------------
    def add_fact(self, content: str, category: str = "事实",
                 importance: int = 1, source: str = "",
                 created_at: Optional[float] = None) -> int:
        now = created_at or time.time()
        cur = self.conn.execute(
            """INSERT INTO facts(content, norm, category, importance, source,
                                 created_at, last_hit_at, hits, active)
               VALUES (?,?,?,?,?,?,?,0,1)""",
            (content, _norm(content), category, int(importance), source, now, now),
        )
        self.conn.commit()
        return cur.lastrowid

    def find_fact_by_norm(self, norm: str) -> Optional[Dict]:
        row = self.conn.execute(
            "SELECT * FROM facts WHERE norm = ? AND active = 1", (norm,)
        ).fetchone()
        return dict(row) if row else None

    def reinforce(self, fact_id: int) -> None:
        """用户重提 / 再次确认：命中数 +1 并刷新最近命中时间（记忆强化）。"""
        self.conn.execute(
            "UPDATE facts SET hits = hits + 1, last_hit_at = ? WHERE id = ?",
            (time.time(), fact_id),
        )
        self.conn.commit()

    def touch(self, fact_ids: List[int]) -> None:
        if not fact_ids:
            return
        self.conn.executemany(
            "UPDATE facts SET hits = hits + 1, last_hit_at = ? WHERE id = ?",
            [(time.time(), fid) for fid in fact_ids],
        )
        self.conn.commit()

    def list_facts(self, active_only: bool = True) -> List[Dict]:
        sql = "SELECT * FROM facts"
        if active_only:
            sql += " WHERE active = 1"
        sql += " ORDER BY importance DESC, last_hit_at DESC"
        return [dict(r) for r in self.conn.execute(sql).fetchall()]

    def deactivate_facts(self, fact_ids: List[int]) -> int:
        """主动遗忘：置 active=0（可审计，不物理删除）。"""
        if not fact_ids:
            return 0
        q = ",".join("?" * len(fact_ids))
        cur = self.conn.execute(
            f"UPDATE facts SET active = 0 WHERE id IN ({q})", fact_ids
        )
        self.conn.commit()
        return cur.rowcount

    def update_fact(self, fact_id: int, content: str, category: str,
                    importance: int) -> bool:
        """纠错编辑：修改一条长期记忆的内容 / 分类 / 重要度，并重算归一化。

        内容为空时拒绝更新，返回 False。
        """
        content = (content or "").strip()
        if not content:
            return False
        importance = int(importance)
        self.conn.execute(
            """UPDATE facts SET content = ?, norm = ?, category = ?,
                                  importance = ? WHERE id = ?""",
            (content, _norm(content), category, importance, fact_id),
        )
        self.conn.commit()
        return True

    # ---------------- 项目任务记录 ----------------
    def add_task(self, summary: str, request: str, intent: str = "desktop_task",
                 executor: str = "local", status: str = "success",
                 plan: Optional[Dict] = None, result: Optional[Dict] = None) -> int:
        now = time.time()
        cur = self.conn.execute(
            """INSERT INTO tasks(summary, request, intent, executor, status,
                                 plan_json, result_json, created_at, finished_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (summary, request, intent, executor, status,
             json.dumps(plan or {}, ensure_ascii=False),
             json.dumps(result or {}, ensure_ascii=False), now, now),
        )
        self.conn.commit()
        return cur.lastrowid

    def list_tasks(self, limit: int = 20) -> List[Dict]:
        rows = self.conn.execute(
            "SELECT * FROM tasks ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["plan"] = _safe_json(d.pop("plan_json", "{}"))
            d["result"] = _safe_json(d.pop("result_json", "{}"))
            out.append(d)
        return out

    # ---------------- 情绪快照（用户情绪 / 桌宠心情双轨） ----------------
    def add_emotion_log(self, source: str, user_kind: str, user_label: str,
                        pet_emotion: str, snapshot: str, tone: str = "") -> int:
        now = time.time()
        cur = self.conn.execute(
            """INSERT INTO emotion_logs(created_at, source, user_kind, user_label,
                                        pet_emotion, snapshot, tone)
               VALUES (?,?,?,?,?,?,?)""",
            (now, source, user_kind, user_label, pet_emotion,
             (snapshot or "")[:200], tone or ""),
        )
        self.conn.commit()
        return cur.lastrowid

    def update_pet_emotion(self, log_id: int, pet_emotion: str) -> None:
        self.conn.execute(
            "UPDATE emotion_logs SET pet_emotion = ? WHERE id = ?",
            (pet_emotion, log_id))
        self.conn.commit()

    def list_emotion_logs(self, limit: int = 50) -> List[Dict]:
        rows = self.conn.execute(
            "SELECT * FROM emotion_logs ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]

    def close(self) -> None:
        self.conn.close()


def _safe_json(text: str) -> Any:
    try:
        return json.loads(text or "{}")
    except Exception:  # noqa: BLE001
        return {}
