# -*- coding: utf-8 -*-
"""打包可上传 GitHub 的干净源码 zip。

排除：构建产物、依赖库、本地模型、运行数据、缓存、日志、真实模型配置和压缩包。
用法：python packaging/make_source_zip.py
"""
from __future__ import annotations

import zipfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
OUTPUT_ZIP = PROJECT_ROOT.parent / "WorkingPet-Clean-干净源码.zip"
ARCHIVE_ROOT = "WorkingPet-Clean"

EXCLUDE_DIRS = {
    ".git",
    ".pytest_cache",
    "__pycache__",
    ".venv",
    "venv",
    "agent_data",
    "demo_data",
    "models",
    "build",
    "dist",
    "app_lib",
    "pyi_lib",
}

EXCLUDE_FILES = {
    "llm_config.json",
}

EXCLUDE_SUFFIXES = {
    ".pyc",
    ".pyo",
    ".log",
    ".zip",
}


def should_include(path: Path) -> bool:
    rel_parts = path.relative_to(PROJECT_ROOT).parts
    if any(part in EXCLUDE_DIRS for part in rel_parts):
        return False
    if path.name in EXCLUDE_FILES:
        return False
    if path.suffix.lower() in EXCLUDE_SUFFIXES:
        return False
    return True


def main() -> None:
    if OUTPUT_ZIP.exists():
        OUTPUT_ZIP.unlink()

    count = 0
    total_size = 0
    with zipfile.ZipFile(OUTPUT_ZIP, "w", compression=zipfile.ZIP_DEFLATED,
                         compresslevel=6) as zf:
        for path in sorted(PROJECT_ROOT.rglob("*")):
            if not path.is_file() or not should_include(path):
                continue
            arcname = str(Path(ARCHIVE_ROOT) / path.relative_to(PROJECT_ROOT))
            zf.write(path, arcname)
            count += 1
            total_size += path.stat().st_size

    print(f"files={count}")
    print(f"source_mb={total_size / 1024 / 1024:.2f}")
    print(f"zip_mb={OUTPUT_ZIP.stat().st_size / 1024 / 1024:.2f}")
    print(OUTPUT_ZIP)


if __name__ == "__main__":
    main()
