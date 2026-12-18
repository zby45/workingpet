# -*- coding: utf-8 -*-
"""语音输入（STT）封装。

识别后端（按优先级）：
1. Vosk 离线识别（推荐）：sounddevice 录音 + 本地中文模型，无需 API Key、
   不依赖外网，适合答辩演示与分享版开箱使用。
2. SpeechRecognition + Google（回退）：装有 speech_recognition 且网络可访问
   Google 语音服务时使用。

录音后端优先 sounddevice（自带 PortAudio，Windows wheel 稳定）。
另提供 :func:`transcribe_wav` 从音频文件识别，便于无麦克风的自动化测试
（D08）与问题排查。

任何依赖、模型或麦克风缺失都 *优雅降级*：``available()`` 为 False 时由 UI
调用 :func:`reason_if_unavailable` 给出可操作提示，绝不向主程序抛异常。
"""
from __future__ import annotations

import array
import importlib.util
import json
import os
import queue
import shutil
import tempfile
import threading
import time
import wave
from pathlib import Path
from typing import List, Optional, Tuple

import workingpet.core.config as config
SAMPLE_RATE = 16000
MODEL_DIR_NAME = "vosk-model-small-cn-0.22"

_MODEL_LOCK = threading.Lock()
_VOSK_MODEL = None


# ================= 依赖与模型探测 =================

def _has(mod: str) -> bool:
    try:
        return importlib.util.find_spec(mod) is not None
    except (ImportError, ValueError):
        return False


def _language() -> str:
    try:
        return config.load_llm_config().get("asr_language", "zh-CN") or "zh-CN"
    except Exception:  # noqa: BLE001
        return "zh-CN"


def _candidate_model_dirs() -> List[Path]:
    """模型可能放置的位置（开发目录 / 打包内置目录 / exe 旁可替换目录）。"""
    dirs: List[Path] = []

    env = os.environ.get("WP_VOSK_MODEL")
    if env:
        dirs.append(Path(env))

    try:
        import workingpet.core.app_paths as app_paths

        # exe 旁的 models 优先（便于不重新打包就替换模型），其次包内只读资源。
        dirs.append(Path(app_paths.APP_DIR) / "models" / MODEL_DIR_NAME)
        dirs.append(Path(app_paths.RES_DIR) / "models" / MODEL_DIR_NAME)
    except Exception:  # noqa: BLE001
        pass

    here = Path(__file__).resolve().parents[2]  # 项目根（原为平铺时的文件目录）
    dirs.append(here / "models" / MODEL_DIR_NAME)
    dirs.append(Path.cwd() / "models" / MODEL_DIR_NAME)
    return dirs


def find_model_dir() -> Optional[Path]:
    """返回包含有效 Vosk 模型结构的目录，找不到返回 None。"""
    for d in _candidate_model_dirs():
        try:
            if d.is_dir() and ((d / "am").is_dir() or (d / "conf" / "mfcc.conf").is_file()):
                return d
        except OSError:
            continue
    return None


def _is_ascii_text(s: str) -> bool:
    try:
        s.encode("ascii")
        return True
    except (UnicodeEncodeError, AttributeError):
        return False


def _windows_short_path(path: Path) -> Optional[Path]:
    """Windows 8.3 短路径（可能为纯 ASCII）；不可用或仍含非 ASCII 时返回 None。"""
    if os.name != "nt":
        return None
    try:
        import ctypes

        buf = ctypes.create_unicode_buffer(1024)
        n = ctypes.windll.kernel32.GetShortPathNameW(str(path), buf, 1024)
        if 0 < n < 1024:
            candidate = Path(buf.value)
            if _is_ascii_text(str(candidate)) and candidate.exists():
                return candidate
    except Exception:  # noqa: BLE001
        return None
    return None


def _ascii_cache_roots() -> List[Path]:
    """纯 ASCII 且当前用户可写的模型缓存根目录（按优先级）。"""
    roots: List[Path] = []

    local_app = os.environ.get("LOCALAPPDATA")
    if local_app and _is_ascii_text(local_app):
        roots.append(Path(local_app) / "WorkingPet" / "models")

    program_data = os.environ.get("PROGRAMDATA")
    if program_data and _is_ascii_text(program_data):
        roots.append(Path(program_data) / "WorkingPet" / "models")

    tmp_dir = tempfile.gettempdir()
    if _is_ascii_text(tmp_dir):
        roots.append(Path(tmp_dir) / "wp_models")

    writable: List[Path] = []
    for root in roots:
        try:
            root.mkdir(parents=True, exist_ok=True)
            probe = root / ".write_test"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink(missing_ok=True)
            writable.append(root)
        except Exception:  # noqa: BLE001
            continue
    return writable


def _model_key_size(model_dir: Path) -> Optional[int]:
    """用声学模型主文件大小判断模型是否完整/已同步。"""
    for rel in ("am/final.mdl", "final.mdl"):
        key_file = model_dir / rel
        if key_file.exists():
            try:
                return key_file.stat().st_size
            except OSError:
                return None
    return None


def _sync_model_to_ascii(model_dir: Path) -> Optional[Path]:
    """把非 ASCII 路径下的模型复制到纯 ASCII 可写缓存（仅首次完整复制）。"""
    src_size = _model_key_size(model_dir)
    for root in _ascii_cache_roots():
        dst = root / MODEL_DIR_NAME
        try:
            dst_size = _model_key_size(dst)
            if dst_size is not None and (src_size is None or dst_size == src_size):
                return dst
            dst.mkdir(parents=True, exist_ok=True)
            shutil.copytree(model_dir, dst, dirs_exist_ok=True)
            if _model_key_size(dst) is not None:
                return dst
        except Exception:  # noqa: BLE001
            continue
    return None


def loadable_model_dir() -> Optional[Path]:
    """返回 Vosk 原生层可稳定打开的模型目录。

    Vosk 的 C++ 文件接口在部分 Windows 版本上无法打开含中文等非 ASCII
    字符的路径，因此依次尝试：原路径（本身 ASCII）-> 8.3 短路径 ->
    复制到 ASCII 缓存。都失败时退回原路径，由调用方异常处理。
    """
    model_dir = find_model_dir()
    if model_dir is None:
        return None
    if _is_ascii_text(str(model_dir)):
        return model_dir

    short = _windows_short_path(model_dir)
    if short is not None:
        return short

    cached = _sync_model_to_ascii(model_dir)
    return cached if cached is not None else model_dir


def _recorder_ready() -> bool:
    return _has("sounddevice") or (_has("pyaudio"))


def _has_input_device() -> Optional[bool]:
    """仅枚举输入端点判断是否存在麦克风（不打开音频流）；无法判断返回 None。"""
    if not _has("sounddevice"):
        return None
    try:
        import sounddevice as sd

        return any(
            int(d.get("max_input_channels", 0) or 0) > 0
            for d in sd.query_devices()
        )
    except Exception:  # noqa: BLE001
        return None


def _vosk_ready() -> bool:
    return _has("vosk") and find_model_dir() is not None


def _google_ready() -> bool:
    # Google 识别走 speech_recognition；录音可复用 sounddevice，因此不强制 pyaudio。
    return _has("speech_recognition")


def engine_name() -> Optional[str]:
    """当前将使用的识别引擎名（vosk / google），都不可用返回 None。"""
    lang = _language().lower()
    forced = os.environ.get("WP_ASR_ENGINE", "").strip().lower()
    if forced == "vosk" and _vosk_ready():
        return "vosk"
    if forced == "google" and _google_ready():
        return "google"

    # 中文优先离线 Vosk；非中文且 Google 可用时交给 Google。
    if lang.startswith("zh") and _vosk_ready():
        return "vosk"
    if _google_ready():
        return "google"
    if _vosk_ready():
        return "vosk"
    return None


def available() -> bool:
    """是否具备“录音 + 至少一个识别引擎”的完整语音输入能力。"""
    return _recorder_ready() and engine_name() is not None


def reason_if_unavailable() -> str:
    """面向用户的不可用原因与修复建议（拼接所有缺失项）。"""
    problems: List[str] = []

    if not _recorder_ready():
        problems.append("缺少录音依赖 sounddevice（可执行 pip install sounddevice）")

    if not _has("vosk") and not _has("speech_recognition"):
        problems.append("缺少识别依赖 vosk（离线）或 SpeechRecognition（在线）")

    if _has("vosk") and find_model_dir() is None and not _google_ready():
        problems.append(
            "缺少离线语音模型 " + MODEL_DIR_NAME +
            "（请放到程序目录的 models 文件夹，或设置环境变量 WP_VOSK_MODEL）"
        )

    if not problems:
        # 依赖看似齐全但仍不可用（例如有 vosk 无模型、有 google 但无录音库）
        if not _recorder_ready():
            pass
        elif engine_name() is None:
            problems.append("未找到可用的识别引擎（离线模型缺失且在线依赖未安装）")

    if not problems and _has_input_device() is False:
        problems.append("未检测到麦克风设备（请连接麦克风或在系统声音设置中启用输入设备）")

    return "；".join(problems) if problems else "语音输入暂不可用"


def status() -> dict:
    """供设置页/自检脚本查看的语音子系统状态。"""
    model = find_model_dir()
    input_count = None
    default_name = None
    try:
        if _has("sounddevice"):
            import sounddevice as sd

            input_count = sum(
                1
                for d in sd.query_devices()
                if int(d.get("max_input_channels", 0) or 0) > 0
            )
            default_idx = sd.default.device[0]
            if isinstance(default_idx, int) and default_idx >= 0:
                default_name = str(sd.query_devices(default_idx).get("name"))
    except Exception:  # noqa: BLE001
        pass

    return {
        "language": _language(),
        "recorder_sounddevice": _has("sounddevice"),
        "recorder_pyaudio": _has("pyaudio"),
        "vosk_package": _has("vosk"),
        "vosk_model_dir": str(model) if model else None,
        "google_speechrecognition": _has("speech_recognition"),
        "input_devices": input_count,
        "default_input_name": default_name,
        "working_input_cfg": _WORKING_INPUT_CFG,
        "engine": engine_name(),
        "available": available(),
        "reason": None if available() else reason_if_unavailable(),
    }


# ================= 录音（16kHz / 单声道 / 16bit PCM） =================

def _rms(pcm: bytes) -> float:
    if not pcm:
        return 0.0
    samples = array.array("h")
    try:
        samples.frombytes(pcm)
    except ValueError:
        return 0.0
    if not samples:
        return 0.0
    total = 0
    for v in samples:
        total += v * v
    return (total / len(samples)) ** 0.5


class _NoSpeech(Exception):
    """开头等待超时仍未检测到人声。"""


def _pcm_to_mono16(raw: bytes, channels: int = 1,
                   framerate: int = SAMPLE_RATE) -> bytes:
    """把任意声道/采样率的 16bit PCM 混音并重采样为 16kHz 单声道。

    刻意只用标准库 ``array``，避免给打包体积增加 numpy 依赖。
    """
    if not raw:
        return b""

    samples = array.array("h")
    try:
        samples.frombytes(raw)
    except ValueError:
        samples.frombytes(raw[: len(raw) - (len(raw) % 2)])

    if channels and channels > 1 and len(samples) >= channels:
        mono = array.array("h")
        usable = len(samples) - (len(samples) % channels)
        for i in range(0, usable, channels):
            total = 0
            for c in range(channels):
                total += samples[i + c]
            mono.append(int(total / channels))
        samples = mono

    if framerate and framerate != SAMPLE_RATE and len(samples) > 1:
        ratio = framerate / SAMPLE_RATE
        out_len = int(len(samples) / ratio)
        resampled = array.array("h")
        last = len(samples) - 1
        for j in range(out_len):
            pos = j * ratio
            i = int(pos)
            frac = pos - i
            if i >= last:
                value = samples[last]
            else:
                value = samples[i] * (1 - frac) + samples[i + 1] * frac
            resampled.append(int(value))
        samples = resampled

    return samples.tobytes()


# 上一次成功打开的 (设备索引, 采样率, 声道)，后续录音优先复用。
_WORKING_INPUT_CFG: Optional[Tuple[int, float, int]] = None


def _input_candidate_configs() -> List[Tuple[int, float, int]]:
    """按优先级生成 ``(设备索引, 采样率, 声道)`` 打开候选。

    部分 Realtek/MME 驱动在强制 16kHz/单声道时会以 ``MME error 1`` 打开失败，
    因此优先使用设备默认采样率与声道，录完再软件转换到 16k 单声道。
    """
    import sounddevice as sd

    try:
        api_names = [h.get("name", "") for h in sd.query_hostapis()]
    except Exception:  # noqa: BLE001
        api_names = []

    try:
        default_in = sd.default.device[0]
    except Exception:  # noqa: BLE001
        default_in = None

    try:
        enumerated = list(enumerate(sd.query_devices()))
    except Exception:  # noqa: BLE001
        enumerated = []

    ranked = []
    for idx, dev in enumerated:
        max_in = int(dev.get("max_input_channels", 0) or 0)
        if max_in <= 0:
            continue

        api = api_names[int(dev.get("hostapi", 0))] if api_names else ""
        rate = float(dev.get("default_samplerate", 44100) or 44100)
        name = str(dev.get("name", ""))

        rank = float(idx)
        if idx == default_in:
            rank -= 10000
        if "WASAPI" in api:
            rank += 100
        elif "WDM-KS" in api:
            rank += 1000
        # 蓝牙免提常为 8kHz 通话音质，作为最后回退。
        if rate <= 8000 or "Hands-Free" in name or "bthhfenum" in name:
            rank += 200

        ranked.append((rank, idx, rate, max_in))

    ranked.sort(key=lambda x: (x[0], x[1]))

    configs: List[Tuple[int, float, int]] = []
    seen = set()

    def add(idx: int, rate: float, channels: int) -> None:
        key = (idx, int(rate), channels)
        if key not in seen:
            seen.add(key)
            configs.append((idx, rate, channels))

    for _rank, idx, rate, max_in in ranked:
        # 设备默认采样率最兼容；声道先单声道，失败再试立体声。
        # 采样率统一在录完后软件转换，因此不再枚举 48k/44.1k/16k 组合，
        # 以免在慢驱动上产生大量阻塞打开。
        add(idx, rate, 1)
        if max_in >= 2:
            add(idx, rate, 2)

    return configs


class _NoInputData(Exception):
    """流能打开但预热期内没有任何音频帧（端点可能未真正就绪）。"""


def _record_once_sounddevice(
    cfg: Tuple[int, float, int],
    timeout: int,
    phrase_limit: int,
    silence_seconds: float = 0.9,
) -> Tuple[bytes, int, int]:
    """按指定设备格式与能量端点检测录音，返回 ``(原始PCM, 采样率, 声道数)``。

    - 开始后 ``timeout`` 秒内一直无人声 -> :class:`_NoSpeech`；
    - 检测到人声后连续 ``silence_seconds`` 秒低能量 -> 提前结束；
    - 最长不超过 ``phrase_limit`` 秒；
    - 预热约 1 秒完全收不到字节 -> :class:`_NoInputData`，交由上层换设备。
    """
    import sounddevice as sd

    device, samplerate, channels = cfg
    block_size = max(1, int(samplerate * 0.03))
    q: "queue.Queue[bytes]" = queue.Queue()

    def _callback(indata, frames, time_info, status):  # noqa: ANN001
        # RawInputStream + dtype=int16 时 indata 是 cdata buffer，直接转 bytes。
        try:
            q.put(bytes(indata))
        except Exception:  # noqa: BLE001
            pass

    frames: List[bytes] = []
    noise_floor = 300.0
    spoken = False
    silence_started: Optional[float] = None
    got_bytes = 0
    start = time.time()
    preheat_deadline = start + min(1.0, max(0.3, timeout))

    with sd.RawInputStream(
        samplerate=int(samplerate),
        blocksize=block_size,
        device=device,
        channels=channels,
        dtype="int16",
        callback=_callback,
    ):
        while True:
            try:
                chunk = q.get(timeout=0.2)
            except queue.Empty:
                chunk = b""

            now = time.time()
            if chunk:
                got_bytes += len(chunk)
                frames.append(chunk)
                level = _rms(chunk)
                # 自适应噪声门限：人声需明显高于当前底噪。
                if level > noise_floor * 3 + 300:
                    spoken = True
                    silence_started = None
                else:
                    noise_floor = 0.9 * noise_floor + 0.1 * level
                    if spoken and silence_started is None:
                        silence_started = now

            elapsed = now - start
            if got_bytes == 0 and not spoken and now >= preheat_deadline:
                raise _NoInputData()
            if not spoken and elapsed >= timeout:
                raise _NoSpeech()
            if spoken and silence_started is not None and \
                    now - silence_started >= silence_seconds:
                break
            if elapsed >= phrase_limit:
                break

    return b"".join(frames), int(samplerate), channels


def _record_sounddevice(timeout: int, phrase_limit: int,
                        silence_seconds: float = 0.9) -> bytes:
    """自动选择可用输入设备录音，并转换为 16kHz/单声道 PCM。"""
    global _WORKING_INPUT_CFG

    configs = _input_candidate_configs()
    if not configs:
        raise RuntimeError("未检测到任何录音输入设备")

    if _WORKING_INPUT_CFG in configs:
        configs.remove(_WORKING_INPUT_CFG)
        configs.insert(0, _WORKING_INPUT_CFG)

    errors: List[str] = []
    for cfg in configs:
        try:
            raw, rate, channels = _record_once_sounddevice(
                cfg, timeout, phrase_limit, silence_seconds
            )
            _WORKING_INPUT_CFG = cfg
            return _pcm_to_mono16(raw, channels, rate)
        except _NoSpeech:
            # 音频流正常，只是超时未检测到人声：记住设备并直接上抛。
            _WORKING_INPUT_CFG = cfg
            raise
        except Exception as e:  # noqa: BLE001  打开失败/无数据则尝试下一组合
            errors.append(f"设备{cfg[0]}@{int(cfg[1])}Hz/{cfg[2]}ch: {e}")
            continue

    detail = " | ".join(errors[:3]) if errors else "无可用输入配置"
    raise RuntimeError(f"所有麦克风组合均无法录音（前几项错误：{detail}）")


def _record_pyaudio(timeout: int, phrase_limit: int) -> bytes:
    """仅有 PyAudio 时的兜底录音（固定时长，简单可靠）。"""
    import pyaudio

    pa = pyaudio.PyAudio()
    try:
        stream = pa.open(
            format=pyaudio.paInt16,
            channels=1,
            rate=SAMPLE_RATE,
            input=True,
            frames_per_buffer=1024,
        )
        frames: List[bytes] = []
        deadline = time.time() + min(timeout + phrase_limit, phrase_limit + 2)
        while time.time() < deadline:
            try:
                frames.append(stream.read(1024, exception_on_overflow=False))
            except Exception:  # noqa: BLE001
                break
        stream.stop_stream()
        stream.close()
        return b"".join(frames)
    finally:
        pa.terminate()


def _record_pcm(timeout: int, phrase_limit: int) -> bytes:
    if _has("sounddevice"):
        return _record_sounddevice(timeout, phrase_limit)
    if _has("pyaudio"):
        return _record_pyaudio(timeout, phrase_limit)
    raise RuntimeError("无可用录音后端")


# ================= Vosk 离线识别 =================

def _get_vosk_model():
    global _VOSK_MODEL
    with _MODEL_LOCK:
        if _VOSK_MODEL is None:
            from vosk import Model, SetLogLevel

            SetLogLevel(-1)  # 关闭 Vosk 原生日志噪声
            model_dir = loadable_model_dir()
            if model_dir is None:
                raise RuntimeError(f"未找到 Vosk 模型 {MODEL_DIR_NAME}")
            _VOSK_MODEL = Model(str(model_dir))
        return _VOSK_MODEL


def _pcm_to_text_vosk(pcm: bytes) -> str:
    from vosk import KaldiRecognizer

    model = _get_vosk_model()
    rec = KaldiRecognizer(model, SAMPLE_RATE)
    rec.SetWords(False)

    step = 4000
    for i in range(0, len(pcm), step):
        rec.AcceptWaveform(pcm[i:i + step])

    try:
        result = json.loads(rec.FinalResult())
    except (ValueError, TypeError):
        result = {}

    text = (result.get("text") or "").strip()
    if _language().lower().startswith("zh"):
        # 中文小模型输出形如 “你 好 小 助”，去掉字间空格。
        text = "".join(text.split())
    return text


# ================= 音频文件 -> 16k 单声道 PCM =================

def wav_to_pcm(path: str) -> bytes:
    """读取 wav 并转为 Vosk 需要的 16kHz/16bit/单声道 PCM（纯标准库重采样）。"""
    with wave.open(str(path), "rb") as wf:
        channels = wf.getnchannels()
        sample_width = wf.getsampwidth()
        framerate = wf.getframerate()
        raw = wf.readframes(wf.getnframes())

    if sample_width != 2:
        raise ValueError("仅支持 16 位 PCM wav 文件")

    return _pcm_to_mono16(raw, channels, framerate)


def transcribe_wav(path: str) -> Tuple[bool, str]:
    """识别本地 wav 文件（无需麦克风），返回 (是否成功, 文本/原因)。"""
    if not _vosk_ready():
        return False, "离线识别未就绪：" + (
            "缺少 vosk 或模型" if _has("vosk") else "未安装 vosk")
    try:
        pcm = wav_to_pcm(path)
        text = _pcm_to_text_vosk(pcm)
    except Exception as e:  # noqa: BLE001
        return False, f"音频识别失败：{e}"

    if not text:
        return False, "未识别到语音内容"
    return True, text


# ================= 对外主入口 =================

def listen_once(timeout: int = 5, phrase_limit: int = 8) -> Tuple[bool, str]:
    """录一句话并识别为文本。返回 (是否成功, 文本或失败原因)。

    保持与旧版一致的二元组返回，供后台线程信号直接 emit。
    """
    if not available():
        return False, reason_if_unavailable()

    engine = engine_name()
    lang = _language()

    try:
        pcm = _record_pcm(timeout, phrase_limit)
    except _NoSpeech:
        return False, "没有听到声音，请再试一次"
    except Exception as e:  # noqa: BLE001
        return False, f"录音失败（可能无麦克风或被占用）：{e}"

    if not pcm:
        return False, "录音为空，请检查麦克风"

    if engine == "vosk":
        try:
            text = _pcm_to_text_vosk(pcm)
        except Exception as e:  # noqa: BLE001
            return False, f"离线识别失败：{e}"
        if not text:
            return False, "没听清，请再说一次"
        return True, text

    # Google 在线回退：复用已录到的 PCM，无需 PyAudio。
    try:
        import speech_recognition as sr

        recognizer = sr.Recognizer()
        audio = sr.AudioData(pcm, SAMPLE_RATE, 2)
        text = recognizer.recognize_google(audio, language=lang)
        if not text:
            return False, "没听清，请再说一次"
        return True, text
    except sr.UnknownValueError:
        return False, "没听清，请再说一次"
    except Exception as e:  # noqa: BLE001
        return False, f"在线识别失败：{e}"
