# -*- coding: utf-8 -*-
"""安全层：操作日志（BackupJournal）+ 失败回滚 + 危险路径拦截。

设计要点：
- 每个可逆动作执行成功后，把撤销所需信息记入日志；
- 任一步骤最终失败时，按日志【逆序】恢复所有已生效操作；
- 回滚同样遵循「不覆盖已存在文件」原则，冲突时记录错误而非破坏数据；
- 动作参数中的路径在进入执行器前先过危险路径检查，违规直接拦截。
"""
import shutil
from pathlib import Path
from typing import Dict, List, Tuple


class BackupJournal:
    """回滚日志：记录「撤销一个已生效操作所需的全部信息」。

    支持两种记录：
    - 文件移动类 {"action", "kind": "move", "old", "new"}：恢复 old/new 路径；
    - 内容覆盖类 {"action", "kind": "text", "path", "old"}：把 path 内容恢复为 old；
    - 剪贴板类  {"action", "kind": "clipboard", "old"}：恢复剪贴板内容。
    """

    def __init__(self):
        self.records: List[Dict] = []

    def record(self, action: str, result: Dict) -> None:
        """从动作执行结果中提取 undo 映射并入库。"""
        for item in result.get("undo") or []:
            if isinstance(item, dict):
                rec = dict(item)
                rec.setdefault("action", action)
                self.records.append(rec)
            else:
                # 兼容旧格式 (old, new) 元组
                old, new = item
                self.records.append(
                    {"action": action, "kind": "move", "old": str(old), "new": str(new)}
                )

    def rollback(self) -> List[str]:
        """逆序回滚所有记录的操作；返回回滚过程中的错误列表。"""
        errors: List[str] = []
        for rec in reversed(self.records):
            kind = rec.get("kind", "move")
            try:
                if kind == "move":
                    self._rollback_move(rec, errors)
                elif kind == "text":
                    self._rollback_text(rec, errors)
                elif kind == "clipboard":
                    self._rollback_clipboard(rec, errors)
                elif kind == "rmdir":
                    self._rollback_rmdir(rec, errors)
            except Exception as e:  # noqa: BLE001
                errors.append(f"回滚失败 {rec.get('old', '?')}: {e}")
        self.records.clear()
        return errors

    def _rollback_move(self, rec: Dict, errors: List[str]) -> None:
        old, new = Path(rec["old"]), Path(rec["new"])
        if not new.exists():
            return  # 目标已不存在，无需回滚
        if old.exists():
            errors.append(f"回滚冲突：{old} 已存在，未覆盖 {new}")
            return
        shutil.move(str(new), str(old))

    def _rollback_text(self, rec: Dict, errors: List[str]) -> None:
        path = Path(rec["path"])
        if not path.exists():
            return
        old = rec.get("old")
        if old is None:
            path.unlink()  # 原本不存在则删除
        else:
            path.write_text(old, encoding="utf-8")

    def _rollback_clipboard(self, rec: Dict, errors: List[str]) -> None:
        _set_clipboard_text(rec.get("old", ""))

    def _rollback_rmdir(self, rec: Dict, errors: List[str]) -> None:
        """仅删除本次新建、且回滚后为空的目录；非空（用户又放了文件）则保留。"""
        p = Path(rec["path"])
        if p.is_dir():
            try:
                if not any(p.iterdir()):
                    p.rmdir()
            except OSError:
                pass


# ================= 危险路径检查 =================
# 系统关键目录前缀（大小写不敏感）；命中即拒绝执行，防止误操作破坏系统。
DANGEROUS_PREFIXES: Tuple[str, ...] = (
    "C:\\WINDOWS", "C:\\PROGRAM FILES", "C:\\PROGRAM FILES (X86)",
    "C:\\PROGRAMDATA", "C:\\$RECYCLE.BIN", "C:\\SYSTEM VOLUME INFORMATION",
    "C:\\RECOVERY", "C:\\PERFLOGS", "C:\\USERS\\PUBLIC",
    "D:\\WINDOWS", "D:\\PROGRAM FILES", "D:\\PROGRAM FILES (X86)",
    "D:\\PROGRAMDATA", "D:\\$RECYCLE.BIN", "D:\\SYSTEM VOLUME INFORMATION",
)
# 磁盘根目录也不允许成为操作目标（路径已去除尾部斜杠，故用盘符形式）
_DISK_ROOTS = ("C:", "D:", "E:", "F:", "G:", "H:", "I:", "J:", "K:", "L:")


def check_path_safety(paths: List[str]) -> List[str]:
    """检查一组路径是否命中危险区，返回违规路径列表；空列表 = 全部安全。

    规则：命中系统关键目录前缀、或恰好是磁盘根目录 → 违规。
    """
    bad: List[str] = []
    for raw in paths or []:
        p = str(raw or "").strip()
        if not p:
            continue
        norm = p.rstrip("\\/").upper()  # 标准化用于判断（去尾部斜杠、大写）
        if any(norm.startswith(prefix) for prefix in DANGEROUS_PREFIXES):
            bad.append(p)
        elif norm in _DISK_ROOTS:
            bad.append(p)
    return bad


def _set_clipboard_text(text: str) -> None:
    """写剪贴板（pywin32；失败静默，仅用于回滚兜底）。"""
    try:
        import win32clipboard

        win32clipboard.OpenClipboard()
        try:
            win32clipboard.EmptyClipboard()
            win32clipboard.SetClipboardData(win32clipboard.CF_UNICODETEXT, text)
        finally:
            win32clipboard.CloseClipboard()
    except Exception:  # noqa: BLE001
        pass
