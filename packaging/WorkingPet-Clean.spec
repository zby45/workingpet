# -*- mode: python ; coding: utf-8 -*-
"""WorkingPet-Clean PyInstaller 配置。

在项目根目录执行：
    python -m PyInstaller packaging/WorkingPet-Clean.spec --noconfirm --clean

可选环境变量 WP_BUILD_PYTHONPATH：
    构建机额外依赖目录，多个路径使用分号分隔（例如离线打包依赖目录）。
"""
import os
import sys

from PyInstaller.utils.hooks import collect_all, collect_submodules

SPECPATH = os.path.abspath(SPECPATH)
PROJECT_ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
PET_SHELL_DIR = os.path.join(PROJECT_ROOT, "pet_shell")

# 允许构建机通过环境变量注入 --target 安装的依赖目录，但不写死任何本机路径。
_extra_paths = []
for item in os.environ.get("WP_BUILD_PYTHONPATH", "").split(os.pathsep):
    item = item.strip()
    if item and os.path.isdir(item):
        _extra_paths.append(item)
        if item not in sys.path:
            sys.path.insert(0, item)

extra_datas = []
extra_binaries = []
extra_hiddenimports = []

# 延迟导入较多或带数据文件/原生库的包，整包收集更稳妥。
for package in (
    "docx",
    "openpyxl",
    "pywinauto",
    "comtypes",
    "pyautogui",
    "pygetwindow",
    "pyscreeze",
    "vosk",
    "sounddevice",
    "_sounddevice_data",
    "speech_recognition",
    "fitz",
):
    try:
        datas, binaries, hidden = collect_all(package)
        extra_datas += datas
        extra_binaries += binaries
        extra_hiddenimports += hidden
    except Exception:
        # 可选依赖未安装时不阻断最小包构建；对应功能运行时会降级或提示。
        pass

# Vosk 模型不随源码分发；若构建机显式放置了模型，则一并打包。
model_name = "vosk-model-small-cn-0.22"
model_src = os.path.join(PROJECT_ROOT, "models", model_name)
model_datas = []
if os.path.isdir(model_src):
    model_datas.append((model_src, os.path.join("models", model_name)))
else:
    print("BUILD WARNING: 未找到 Vosk 模型，离线语音识别将不可用：%s" % model_src)

gui_modules = [
    "pet_app",
    "pet_character",
    "emotion",
    "emotion_face",
    "tts",
    "hotkey",
    "settings_dialog",
    "memory_dialog",
    "schedule_dialog",
    "snippet_dialog",
    "task_history_dialog",
]

hiddenimports = (
    collect_submodules("workingpet")
    + gui_modules
    + [
        "pythoncom",
        "pywintypes",
        "win32clipboard",
        "win32con",
        "win32gui",
        "win32com",
        "win32com.client",
        "cffi",
        "pycparser",
    ]
    + extra_hiddenimports
)

datas = [
    (os.path.join(PROJECT_ROOT, "pet_shell", "assets", "pet.png"), "assets"),
] + model_datas + extra_datas

a = Analysis(
    [os.path.join(PET_SHELL_DIR, "pet_app.py")],
    pathex=_extra_paths + [PROJECT_ROOT, PET_SHELL_DIR],
    binaries=extra_binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # 主链路不直接使用 numpy/pandas/scipy；排除可显著减小体积。
    # python-docx、openpyxl、Pillow 均不强制依赖 numpy。
    excludes=[
        "numpy",
        "pandas",
        "scipy",
        "matplotlib",
        "numba",
        "PyQt5",
        "PyQt6",
    ],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="WorkingPet-Clean",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    name="WorkingPet-Clean",
)
