# -*- coding: utf-8 -*-
"""pytest 全局隔离：测试一律使用 demo_data 沙箱，避免触碰真实桌面/文档。"""
import os

os.environ.setdefault("WORKPET_FS_MODE", "sandbox")
