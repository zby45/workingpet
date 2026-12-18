# -*- coding: utf-8 -*-
"""执行控制器：逐步执行 -> 校验 -> 重试 -> 失败即回滚。

- 每步最多重试 MAX_RETRY 次；
- 校验不通过视为该步失败；
- 任一步最终失败：立即回滚全部已生效操作，并终止后续步骤。
- 通过 listener 发出执行事件（见 events.py），不传 listener 时行为与旧版一致。
"""
import time
from typing import Dict, List, Optional

from workingpet.execution.actions import ACTIONS
from workingpet.core.events import NullListener, Listener
from workingpet.core.safety import BackupJournal, check_path_safety

MAX_RETRY = 2

# 每种动作参数里属于「路径」的字段，执行前要过安全检查
PATH_PARAMS: Dict[str, List[str]] = {
    "create_folder": ["path"],
    "move_files": ["source", "dest"],
    "copy_files": ["source", "dest"],
    "rename_files": ["directory"],
    "rename_file": ["path"],
    "fill_excel": ["file"],
    "generate_document": ["source_file", "output_file"],
    "write_text_file": ["file"],
    "launch_app": ["target"],
    "organize_files": ["directory"],
    "find_files": ["directory"],
    "batch_rename": ["directory"],
    "compress_files": ["source", "dest"],
    "extract_archive": ["archive", "dest"],
    "find_duplicates": ["directory"],
    "cleanup_duplicates": ["directory"],
    # 系统 / 读取类扩展动作
    "screenshot": ["file"],
    "open_folder": ["path"],
    "create_shortcut": ["target"],
    "read_text_file": ["file"],
    "read_excel_summary": ["file"],
    "copy_to_desktop": ["source"],
    # 文本 / 图片扩展动作
    "text_stats": ["file"],
    "text_polish": ["file"],
    "image_resize": ["source", "dest"],
    "image_convert": ["source", "dest"],
}


def _unsafe_paths(step: Dict) -> List[str]:
    """收集该步骤参数中的路径字段并做安全检查，返回违规路径列表。"""
    action = step.get("action", "")
    params = step.get("params") or {}
    fields = PATH_PARAMS.get(action, [])
    paths = [str(params.get(f, "")) for f in fields if params.get(f)]
    return check_path_safety(paths)


MAX_REPLAN = 2


def run_steps(steps: List[Dict], journal: BackupJournal = None,
              listener: Optional[Listener] = None,
              replan_callback: Optional[callable] = None,
              cancel_token=None) -> List[Dict]:
    """执行步骤序列，返回每步的执行报告列表。

    流程：逐步执行 -> 校验 -> 单步最多 MAX_RETRY 次重试；
    单步仍失败时：
      1) 若提供 replan_callback 且重规划次数 < MAX_REPLAN，则把
         (completed, failed_step, error) 交给回调，回调返回新的剩余步骤
         列表时，从断点用新方案继续执行（已完成步骤不回滚、保留副作用）；
      2) 重规划无法挽救（回调返回空/异常或次数用尽），再逆序回滚。

    报告元素: {"index","action","status"(ok|skipped|failed),"detail","attempts"}
    skipped 表示幂等/无需操作（目录已存在、没有可处理的文件），无副作用、不回滚、不阻断。
    失败时报告末尾附带 "rollback_errors"。
    """
    listener = listener or NullListener()
    journal = journal or BackupJournal()
    results: List[Dict] = []
    listener.run_started(len(steps))
    replan_used = 0

    def _stop_by_user():
        """协作式取消收尾：保留已完成步骤，发取消/结束事件，不自动回滚。"""
        reason = getattr(cancel_token, "reason", "") or "用户手动停止"
        listener.run_cancelled(results, reason)
        listener.run_finished(results, False)
        return results

    i = 0
    while i < len(steps):
        # 取消检查点：尚未开始的步骤不再执行（正在执行的单步需等其返回）。
        if cancel_token is not None and cancel_token.cancelled:
            return _stop_by_user()
        step = steps[i]
        idx = i + 1
        action = step["action"]
        params = step.get("params") or {}
        entry = {"index": idx, "action": action, "status": "ok",
                 "detail": "", "attempts": 0}
        listener.step_started(idx, action, params)

        bad = _unsafe_paths(step)
        if bad:
            entry["status"] = "failed"
            entry["detail"] = f"安全拦截：目标路径在系统保护区，已拒绝执行（{bad}）"
            results.append(entry)
            listener.step_failed(idx, action, entry["detail"], 0)
            listener.rollback_started()
            rollback_errors = journal.rollback()
            entry["rollback_errors"] = rollback_errors
            listener.rollback_finished(rollback_errors)
            listener.run_finished(results, False)
            return results

        last_err = "未知错误"
        passed = False
        skipped = False
        for attempt in range(1, MAX_RETRY + 1):
            if cancel_token is not None and cancel_token.cancelled:
                return _stop_by_user()
            entry["attempts"] = attempt
            listener.step_attempt(idx, attempt, action)
            try:
                res = ACTIONS[action]["exec"](params)
                if res.get("skipped"):
                    entry["status"] = "skipped"
                    entry["detail"] = res.get("detail", "无需操作，自动跳过")
                    skipped = True
                    break
                passed, detail = ACTIONS[action]["verify"](params, res)
                if passed:
                    entry["detail"] = res.get("detail") or detail
                    # 透传动作返回的附加载荷（论文候选 papers / 分析报告 analysis 等），
                    # 供前端列表点选与报告导出使用；不影响回滚日志。
                    for k, v in res.items():
                        if k not in ("ok", "detail", "undo", "skipped"):
                            entry[k] = v
                    journal.record(action, res)
                    break
                last_err = detail or "校验未通过"
            except Exception as e:  # noqa: BLE001
                last_err = str(e)
            if attempt < MAX_RETRY:
                listener.step_retry(idx, attempt, last_err)
            # 重试等待可被取消立即唤醒，避免点了停止还要等满退避时间。
            if cancel_token is not None:
                if cancel_token.wait(0.3):
                    return _stop_by_user()
            else:
                time.sleep(0.3)

        if skipped:
            # 幂等/预期内情况：无副作用，不写回滚日志、不重规划、不中断后续步骤
            listener.step_skipped(idx, action, entry["detail"])
            results.append(entry)
            i += 1
            continue

        if not passed:
            if replan_callback is not None and replan_used < MAX_REPLAN:
                replan_used += 1
                listener.replanning(idx, action, last_err, replan_used)
                new_remaining = None
                try:
                    new_remaining = replan_callback(
                        completed=[dict(r) for r in results],
                        failed_step=step, error=last_err)
                except Exception as e:  # noqa: BLE001
                    new_remaining = None
                    last_err = f"重规划异常：{e}"
                if (isinstance(new_remaining, list) and new_remaining
                        and all(isinstance(x, dict) and x.get("action")
                               for x in new_remaining)):
                    listener.replanned(idx, len(new_remaining))
                    steps = steps[:i] + new_remaining
                    continue

            entry["status"] = "failed"
            entry["detail"] = f"执行失败（重试{MAX_RETRY}次）：{last_err}"
            results.append(entry)
            listener.step_failed(idx, action, last_err, MAX_RETRY)
            listener.rollback_started()
            rollback_errors = journal.rollback()
            entry["rollback_errors"] = rollback_errors
            listener.rollback_finished(rollback_errors)
            listener.run_finished(results, False)
            return results

        listener.step_succeeded(idx, action, entry["detail"], entry["attempts"])
        results.append(entry)
        i += 1

    listener.run_finished(results, True)
    return results
