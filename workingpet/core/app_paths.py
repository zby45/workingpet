# -*- coding: utf-8 -*-
"""运行路径：区分只读资源目录与可写用户目录，兼容开发环境与 PyInstaller 打包。"""
import sys
from pathlib import Path

FROZEN = bool(getattr(sys, "frozen", False))

if FROZEN:
    RES_DIR = Path(getattr(sys, "_MEIPASS", "")).resolve()
    APP_DIR = Path(sys.executable).resolve().parent
else:
    # 本文件位于 <根>/workingpet/core/app_paths.py，需上溯两级到项目根。
    RES_DIR = Path(__file__).resolve().parents[2]
    APP_DIR = RES_DIR

if FROZEN:
    PET_PNG = RES_DIR / "assets" / "pet.png"
else:
    PET_PNG = RES_DIR / "pet_shell" / "assets" / "pet.png"
