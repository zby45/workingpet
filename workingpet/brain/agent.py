# -*- coding: utf-8 -*-
"""桌面智能体编排器（核心，与 UI 解耦）。

把意图路由、分层记忆、规划、人在回路确认、执行与回滚、任务后记忆提炼
串成一个完整闭环。CLI（main.py）与未来的桌宠 GUI 都只负责：
    resp = agent.receive(text)   # 收到指令
    -> 若需要确认，展示预览后调用 agent.proceed(True/False)
    -> 其余类型直接展示 resp 中的文本 / 结果。

返回的 resp 为 dict，type 取值：
    chat / memory_list / memory_forget / need_info /
    confirm_required / task_result / task_canceled / error
"""
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional

# 本文件位于 <根>/workingpet/brain/，上溯两级到项目根，再接入 pet_shell GUI 模块。
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "pet_shell"))

from workingpet.core.cancellation import CancelToken
from workingpet.core.events import Listener, NullListener
from workingpet.brain.llm_client import LLMClient
from emotion import detect_user_emotion
from workingpet.memory.consolidate import Consolidator
from workingpet.memory.recall import RecallEngine, tokenize
from workingpet.memory.store import MemoryStore
from workingpet.brain.planner import Planner
from workingpet.brain.router import IntentRouter
from workingpet.execution.runner import run_steps
from workingpet.brain.schema import steps_to_text
from workingpet.channels.wake import detect_and_strip


class DesktopAgent:
    def __init__(self, llm: Optional[LLMClient] = None,
                 memory: Optional[MemoryStore] = None,
                 listener: Optional[Listener] = None,
                 enable_memory: bool = True):
        self.llm = llm or LLMClient()
        self.router = IntentRouter()
        self.planner = Planner(self.llm)
        self.listener = listener or NullListener()
        self.enable_memory = enable_memory
        if enable_memory:
            self.memory = memory or MemoryStore()
            self.recall = RecallEngine(self.memory)
            self.consolidator = Consolidator(self.llm, self.memory)
        else:
            self.memory = None
            self.recall = None
            self.consolidator = None
        self._pending: Optional[Dict] = None  # {"request", "plan"}
        self._pending_need: Optional[Dict] = None  # {"request", "plan"} 上一轮缺信息待补全
        self._cancel_token: Optional[CancelToken] = None  # 执行中任务的取消信号
        self.chat_tone: str = ""  # 由外壳按用户情绪注入的一次性语气提示
        self.last_recalled: List[Dict] = []  # 最近一次召回的长期记忆（可见化用）
        self._emotion_log_id: Optional[int] = None  # 本轮情绪快照 id（待补桌宠心情）

    def set_chat_tone(self, tone: str) -> None:
        """设置下一轮普通对话的语气提示（共情用），用完即清。"""
        self.chat_tone = (tone or "").strip()

    def reload_llm(self):
        """设置面板保存新 API 配置后热重载：重建 LLM 客户端并同步给规划/记忆提炼。

        无需重启程序；替换引用是原子操作，正在执行中的任务仍用旧客户端跑完。
        """
        import workingpet.core.config as _config
        _config.reload_llm_config()
        self.llm = LLMClient()
        self.planner.llm = self.llm
        if self.consolidator is not None:
            self.consolidator.llm = self.llm
        return self.llm

    # ================= 记忆管理（供 UI 直接调用） =================
    def list_memory(self, active_only: bool = True) -> list:
        """返回长期记忆事实列表（供记忆窗口展示）。"""
        if not self.memory:
            return []
        return self.memory.list_facts(active_only=active_only)

    def forget_by_ids(self, fact_ids: list) -> int:
        """按 id 精确遗忘选中的记忆，返回遗忘条数。"""
        if not self.memory or not fact_ids:
            return 0
        return self.memory.deactivate_facts(list(fact_ids))

    def update_fact(self, fact_id: int, content: str, category: str,
                    importance: int) -> bool:
        """纠错编辑一条长期记忆（内容/分类/重要度）。"""
        if not self.memory:
            return False
        return self.memory.update_fact(fact_id, content, category, importance)

    def list_emotion_logs(self, limit: int = 50) -> list:
        """返回最近情绪快照（用户情绪 / 桌宠心情双轨，供记忆窗口查看）。"""
        if not self.memory:
            return []
        return self.memory.list_emotion_logs(limit=limit)

    def record_pet_emotion(self, pet_emotion: str) -> None:
        """把本轮桌宠主心情回写到最近一条情绪快照（用户情绪已落库）。"""
        if self.memory and self._emotion_log_id is not None:
            self.memory.update_pet_emotion(self._emotion_log_id, pet_emotion)

    @staticmethod
    def _recalled_brief(facts: list) -> List[Dict]:
        """精简召回条目，去掉内部大字段，供界面展示。"""
        return [{
            "id": f.get("id"), "content": f.get("content", ""),
            "category": f.get("category", "事实"), "source": f.get("source", ""),
            "hits": f.get("hits", 0),
        } for f in facts]

    def list_task_history(self, limit: int = 50) -> list:
        """返回历史任务记录（最近在前，供任务历史窗口展示）。"""
        if not self.memory:
            return []
        return self.memory.list_tasks(limit=limit)

    # ================= 接收指令 =================
    def receive(self, text: str, source: str = "文本") -> Dict:
        text = (text or "").strip()
        if not text:
            return {"type": "error", "message": "指令为空"}
        # 唤醒词剥除（关闭时透传原文）；剥除后为空表示仅唤起，回一句问候
        _, text = detect_and_strip(text)
        if not text:
            return {"type": "chat", "reply": "我在呢，需要我帮你做什么？", "recalled": []}
        if self.memory:
            self.memory.add_message("user", text)
            self.memory.prune_messages()

        # 情绪快照：先落用户情绪，桌宠心情在结果阶段回写
        emo = detect_user_emotion(text)
        self._emotion_log_id = None
        if self.memory and emo.get("kind"):
            self._emotion_log_id = self.memory.add_emotion_log(
                source, emo.get("kind", ""), emo.get("label", ""),
                "", text, emo.get("tone", ""))

        intent, meta = self.router.classify(text)

        # 上一轮缺信息待补全：本条优先视为对原指令的槽位补充，合并后重新规划。
        # 自动化/真实用户常只回答一个值（如“记事本”“下载文件夹”），这类短回答
        # 会被路由判成闲聊，因此不能仅在 desktop_task 意图下才合并。
        if self._pending_need:
            if len(text) <= 12 and re.search(
                    r"算了|不用了|取消|不要了|放弃|先不弄|不弄了|别弄了", text):
                self._pending_need = None
                return {"type": "task_canceled",
                        "message": "好的，已取消刚才需要补充信息的操作。"}
            slot_like = self._looks_like_slot_answer(text)
            if intent == "desktop_task" or slot_like:
                original = self._pending_need["request"]
                combined = f"{original}。补充：{text}"
                return self._handle_desktop(combined)
            # 明显转向的长闲聊/其他意图：放弃待补全，走正常分发
            self._pending_need = None

        if intent == "chat":
            return self._handle_chat(text)
        if intent == "memory_list":
            return self._handle_memory_list()
        if intent == "memory_forget":
            return self._handle_forget(meta.get("target", ""))
        if intent == "memory_remember":
            return self._handle_remember(meta.get("target", ""))
        return self._handle_desktop(text)

    # ================= 确认后执行 =================
    def proceed(self, approved: bool) -> Dict:
        if not self._pending:
            return {"type": "error", "message": "当前没有待确认的任务"}
        request = self._pending["request"]
        plan = self._pending["plan"]
        self._pending = None

        if not approved:
            if self.memory:
                self.consolidator.record_task(request, plan, [],
                                              status="canceled")
            return {"type": "task_canceled", "message": "已取消本次执行。"}

        token = CancelToken()
        self._cancel_token = token
        try:
            results = run_steps(
                plan["steps"], listener=self.listener,
                replan_callback=self._make_replan_callback(request),
                cancel_token=token)
        finally:
            self._cancel_token = None

        skipped_n = sum(1 for r in results if r["status"] == "skipped")
        failed_n = sum(1 for r in results if r["status"] == "failed")

        # 用户在步骤边界主动停止：保留已完成步骤，不按失败回滚，也不做成功记忆固化。
        if token.cancelled:
            done_n = sum(1 for r in results if r["status"] in ("ok", "skipped"))
            if self.memory:
                self.consolidator.record_task(
                    request, plan, results, status="canceled")
            return {"type": "task_stopped", "results": results, "success": False,
                    "stopped": True, "completed_count": done_n,
                    "skipped_count": skipped_n, "failed_count": failed_n,
                    "message": (f"已停止后续操作，完成 {done_n} 步；"
                                "已生效的操作保留，未自动回滚。"),
                    "plan": plan}

        success = bool(results) and failed_n == 0
        rollback_errors = results[-1].get("rollback_errors", []) if results else []

        consolidated = {"saved": 0, "reinforced": 0}
        if self.memory:
            self.consolidator.record_task(
                request, plan, results,
                status="success" if success else "failed")
            if success:
                consolidated = self.consolidator.consolidate_task(
                    request, plan, results)

        return {"type": "task_result", "results": results, "success": success,
                "skipped_count": skipped_n,
                "failed_count": failed_n,
                "rollback_errors": rollback_errors,
                "consolidated": consolidated, "plan": plan}

    def cancel_current_task(self, reason: str = "用户手动停止") -> bool:
        """请求停止当前正在执行的任务（协作式，当前动作结束后生效）。

        返回 True 表示确有执行中的任务并已发出停止信号；False 表示当前没有
        正在执行的步骤（可能处于确认/缺信息阶段，或任务已结束）。
        """
        token = self._cancel_token
        if token is None:
            return False
        token.cancel(reason)
        return True

    def _make_replan_callback(self, request: str):
        """失败回调：把现场交给规划器换个办法；任何异常都返回空（安全回滚）。"""
        def cb(completed, failed_step, error):
            try:
                return self.planner.replan(request, completed, failed_step, error)
            except Exception:  # noqa: BLE001
                return []
        return cb

    @staticmethod
    def _looks_like_slot_answer(text: str) -> bool:
        """判断待补全后的短回答是否像一个槽位值（路径/地点/程序名/单元格等）。"""
        t = (text or "").strip()
        if not t:
            return False
        # 盘符路径或带扩展名的文件名，长度不受限
        if re.search(r"[A-Za-z]:[\\/]", t) or re.search(r"\.[A-Za-z0-9]{2,4}$", t):
            return True
        if any(w in t for w in (
                "桌面", "下载", "文档", "文件夹", "记事本", "计算器", "画图",
                "资源管理器", "浏览器", "word", "excel", "wps")):
            return True
        # 单元格 / 纯序号 / 引号名称
        if re.search(r"[A-Za-z]{1,3}\d{1,4}", t) or re.fullmatch(r"\d{1,3}", t):
            return True
        # 短的名词性回答，且不是一个完整疑问/闲聊句
        if len(t) <= 20 and not re.search(
                r"[？?]|为什么|怎么办|是什么|你是谁|讲个|笑话|天气|几点", t):
            return True
        return False

    # ================= 各意图处理 =================
    def _handle_chat(self, text: str) -> Dict:
        hint = ""
        history = []
        if self.memory:
            history = self.memory.recent_messages()
            facts = self.recall.recall(text)
            self.last_recalled = self._recalled_brief(facts)
            hint = self.recall.to_context(facts)
        else:
            self.last_recalled = []
        if self.chat_tone:
            hint = (hint + "\n\n" + self.chat_tone).strip() if hint else self.chat_tone
        reply = self.llm.chat(text, history=history, extra_context=hint)
        self.chat_tone = ""  # 一次性，用完即清，避免污染后续对话
        if self.memory:
            self.memory.add_message("assistant", reply)
        return {"type": "chat", "reply": reply, "recalled": self.last_recalled}

    def _handle_memory_list(self) -> Dict:
        facts = self.memory.list_facts() if self.memory else []
        if not facts:
            reply = "我目前还没有记住任何长期信息。"
        else:
            lines = [f"{i+1}. [{f['category']}] {f['content']}"
                     f"（重要度{f['importance']}，命中{f['hits']}次）"
                     for i, f in enumerate(facts)]
            reply = "我目前记住了这些长期信息：\n" + "\n".join(lines)
        return {"type": "memory_list", "reply": reply, "facts": facts}

    def _handle_forget(self, target: str) -> Dict:
        if not self.memory:
            return {"type": "memory_forget", "reply": "记忆模块未启用。"}
        if not target:
            return {"type": "need_info",
                    "question": "你想让我忘掉哪条记忆？可以说关键词，比如「忘掉论文文件夹」。"}
        qtokens = set(tokenize(target))
        facts = self.memory.list_facts()
        hit_ids = []
        for f in facts:
            if qtokens & set(tokenize(f["content"])):
                hit_ids.append(f["id"])
        if not hit_ids:
            return {"type": "memory_forget",
                    "reply": f"没有找到与「{target}」相关的记忆。"}
        n = self.memory.deactivate_facts(hit_ids)
        return {"type": "memory_forget",
                "reply": f"已忘掉 {n} 条与「{target}」相关的记忆。"}

    def _handle_remember(self, target: str) -> Dict:
        """主动记忆写入：把用户声明的偏好/事实直接落成长期记忆。"""
        if not self.memory:
            return {"type": "memory_remember", "reply": "记忆模块未启用。"}
        target = (target or "").strip()
        if not target:
            return {"type": "need_info",
                    "question": "想让我记住什么？例如「记住：我不吃香菜」。"}
        existing = self.memory.find_fact_by_norm(target)
        if existing:
            self.memory.reinforce(existing["id"])
            reply = f"这条我已经记住啦：{target}"
        else:
            self.memory.add_fact(target, category="偏好", importance=2,
                                 source="用户主动")
            reply = f"已记住：{target}"
        return {"type": "memory_remember", "reply": reply}

    @staticmethod
    def _planner_warning(plan: Dict) -> str:
        """在线规划失败、客户端降级到本地规则时，生成可直接展示的提示；正常为空。"""
        reason = ""
        if isinstance(plan, dict):
            reason = str(plan.get("_fallback_reason") or "").strip()
        if not reason:
            return ""
        return ("云端规划暂时不可用（" + reason +
                "），已自动改用内置本地规则生成计划；复杂指令可能需要补充信息或稍后重试。")

    def _handle_desktop(self, text: str) -> Dict:
        hint = ""
        if self.memory:
            facts = self.recall.recall(text, touch=True)
            self.last_recalled = self._recalled_brief(facts)
            hint = self.recall.to_context(facts)
        else:
            self.last_recalled = []
        plan, errors = self.planner.plan(text, memory_hint=hint)
        warning = self._planner_warning(plan)
        if errors:
            return {"type": "error", "recalled": self.last_recalled,
                    "warning": warning,
                    "message": "规划结果校验失败：\n" + "\n".join(f"- {e}" for e in errors)}
        question = self.planner.ask_for_missing(plan)
        if question:
            self._pending_need = {"request": text, "plan": plan}
            return {"type": "need_info", "question": question, "plan": plan,
                    "warning": warning, "recalled": self.last_recalled}
        self._pending_need = None
        self._pending = {"request": text, "plan": plan}
        return {"type": "confirm_required", "task": plan.get("task", text),
                "preview": steps_to_text(plan["steps"]), "plan": plan,
                "warning": warning,
                "memory_used": hint, "recalled": self.last_recalled}
