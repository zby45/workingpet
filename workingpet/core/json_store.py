# -*- coding: utf-8 -*-
"""统一的本地 JSON 存储基类。

收敛 todo_store / reminder_store / schedule_store 等模块重复的
「定位文件 -> 容错读取 -> 建目录 -> 写入」逻辑，并补齐三个可靠性细节：

- 线程安全：进程内可重入锁，避免桌宠 UI、调度线程、Agent 线程并发读改写时互相覆盖；
- 原子写入：先写同目录临时文件再 os.replace，写到一半崩溃/断电不会留下半截 JSON；
- 损坏留证：JSON 解析失败时把原文件改名为 *.corrupt-时间戳 备份，而不是被下一次
  save 直接覆盖，便于人工恢复。

路径支持传入固定 Path，也支持传入返回路径的可调用对象——后者用于兼容各 store
原有的 ``_file()`` 动态路径（测试或运行时切换 config.DATA_DIR 后立即生效）。
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional


class JsonStore:
    """单个 JSON 文件的线程安全读写器。

    :param path: 文件路径（Path/str），或返回路径的无参可调用对象。
    :param default_factory: 无参工厂，文件不存在或内容损坏时生成默认数据
                            （如 list、lambda: {"jobs": []}）。
    :param backup_corrupt: 解析失败时是否备份损坏文件。
    """

    def __init__(
        self,
        path: Any,
        default_factory: Callable[[], Any] = list,
        *,
        backup_corrupt: bool = True,
    ) -> None:
        self._path = path if callable(path) else lambda: Path(path)
        self._factory = default_factory
        self._backup_corrupt = backup_corrupt
        self._lock = threading.RLock()

    @property
    def path(self) -> Path:
        """当前实际文件路径（每次动态解析，跟随 config.DATA_DIR 变化）。"""
        return Path(self._path())

    def _default(self) -> Any:
        return self._factory()

    def load(self) -> Any:
        """读取并反序列化；文件不存在/损坏时返回默认值。"""
        with self._lock:
            path = self.path
            if not path.exists():
                return self._default()
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                if self._backup_corrupt:
                    self._quarantine(path)
                return self._default()

    def save(self, data: Any) -> None:
        """原子写入 JSON（UTF-8、缩进 2、不转义中文）。"""
        with self._lock:
            path = self.path
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(
                dir=str(path.parent), prefix=".tmp_", suffix=".json"
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False, indent=2)
                    f.flush()
                    try:
                        os.fsync(f.fileno())
                    except OSError:
                        pass
                os.replace(tmp_name, path)
            except Exception:
                # 写入失败时清理临时文件，避免残留；正式文件保持上一个完整版本。
                try:
                    if os.path.exists(tmp_name):
                        os.unlink(tmp_name)
                except OSError:
                    pass
                raise

    def update(self, mutator: Callable[[Any], Optional[Any]]) -> Any:
        """在同一把锁内完成「读-改-写」。

        ``mutator(data)`` 通常直接原地修改 data；若它返回非 None 值，则用返回值
        作为新数据整体替换。返回最终落盘的数据。
        """
        with self._lock:
            data = self.load()
            replaced = mutator(data)
            if replaced is not None:
                data = replaced
            self.save(data)
            return data

    def _quarantine(self, path: Path) -> Optional[Path]:
        """把损坏的 JSON 改名备份；备份失败不影响主流程。"""
        try:
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            backup = path.with_name(f"{path.name}.corrupt-{stamp}")
            i = 1
            while backup.exists():
                backup = path.with_name(f"{path.name}.corrupt-{stamp}-{i}")
                i += 1
            path.rename(backup)
            return backup
        except OSError:
            return None
