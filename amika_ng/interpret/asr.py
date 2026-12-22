"""whisper.cpp 本地语音识别适配（调用随安装包分发的 whisper-cli.exe）。

- 不依赖任何云端接口；模型为 ggml 量化文件；
- 支持标准模型 / 高精度大模型（两遍校正）两套配置；
- 只接受 16kHz 单声道 16 位 WAV，其它 WAV 会用标准库转成该格式。
"""
from __future__ import annotations

import array
import json
import re
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path
from typing import Iterable, Optional

from .models import AsrSegment, InterpretError


class AsrError(InterpretError):
    pass


class AsrUnavailable(AsrError):
    """找不到 whisper.cpp 可执行文件或模型文件。"""


def _resample_pcm16(data: bytes, from_rate: int, to_rate: int) -> bytes:
    if from_rate == to_rate:
        return data
    try:
        import audioop  # Python 3.11 仍内置；3.13 移除
        converted, _ = audioop.ratecv(data, 2, 1, from_rate, to_rate, None)
        return converted
    except Exception as exc:  # pragma: no cover - 需要非 16k 输入才会触发
        raise AsrError(
            f"无法重采样 {from_rate}Hz → {to_rate}Hz（请使用 16kHz 单声道 WAV，或用 ffmpeg 转换）: {exc}"
        ) from exc


def ensure_wav_16k_mono(path: str | Path, out_dir: Optional[str | Path] = None) -> Path:
    """确保输入是 16kHz 单声道 16 位 WAV；必要时转换到临时文件。

    始终返回绝对路径：whisper-cli 以 binary 所在目录为 cwd 运行，相对路径会找不到输入。
    """
    src = Path(path).resolve()
    if not src.is_file():
        raise AsrError(f"音频文件不存在：{src}")
    try:
        with wave.open(str(src), "rb") as wav:
            channels = wav.getnchannels()
            width = wav.getsampwidth()
            rate = wav.getframerate()
            frames = wav.readframes(wav.getnframes())
    except wave.Error as exc:
        raise AsrError(f"仅支持 PCM WAV 音频：{exc}") from exc
    if channels == 1 and width == 2 and rate == 16000:
        return src
    if width != 2:
        raise AsrError("仅支持 16 位 PCM WAV；请用 ffmpeg 转为 16kHz 单声道 16 位 WAV")
    samples = array.array("h")
    samples.frombytes(frames)
    if channels > 1:
        # 取平均混成单声道
        mono = array.array("h", [0] * (len(samples) // channels))
        for i, value in enumerate(samples):
            mono[i // channels] += value // channels
        samples = mono
    pcm = samples.tobytes()
    pcm = _resample_pcm16(pcm, rate, 16000)
    target_dir = Path(out_dir) if out_dir else Path(tempfile.mkdtemp(prefix="amika_ng_asr_"))
    target_dir.mkdir(parents=True, exist_ok=True)
    out = target_dir / (src.stem + ".16k.wav")
    with wave.open(str(out), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(pcm)
    return out.resolve()


def _parse_whisper_timestamp(value: str) -> float:
    """解析 '00:00:01,500' 形式的时间戳（秒）。"""
    m = re.match(r"(\d+):(\d+):(\d+)[,.](\d+)", str(value or ""))
    if not m:
        return 0.0
    h, mi, se, ms = m.groups()
    return int(h) * 3600 + int(mi) * 60 + int(se) + int(ms) / (10 ** len(ms))


class WhisperCppAsr:
    """调用 whisper-cli.exe（whisper.cpp）对 WAV 文件做识别。"""

    def __init__(self, binary: str | Path, model: str | Path, *,
                 threads: int = 0, language: str = "auto",
                 timeout_s: float = 900.0, extra_args: Iterable[str] = (),
                 prompt: str = ""):
        self.binary = Path(binary)
        self.model = Path(model)
        self.threads = int(threads or 0)
        self.language = language or "auto"
        self.timeout_s = float(timeout_s)
        self.extra_args = [str(a) for a in extra_args]
        self.prompt = prompt or ""

    # ------------------------------------------------------------------ 校验
    def available(self) -> bool:
        return self.binary.is_file() and self.model.is_file()

    def validate(self) -> None:
        if not self.binary.is_file():
            candidate = shutil.which(self.binary.name)
            if candidate:
                self.binary = Path(candidate)
            else:
                raise AsrUnavailable(f"找不到 whisper.cpp 可执行文件：{self.binary}")
        if not self.model.is_file():
            raise AsrUnavailable(f"找不到语音识别模型：{self.model}")

    # ------------------------------------------------------------------ 命令
    def build_command(self, wav_path: Path, out_prefix: Path, language: str) -> list[str]:
        cmd = [
            str(self.binary),
            "-m", str(self.model),
            "-f", str(wav_path),
            "-l", language or "auto",
            "-oj",
            "-of", str(out_prefix),
        ]
        if self.threads > 0:
            cmd += ["-t", str(self.threads)]
        if self.prompt:
            cmd += ["--prompt", self.prompt]
        cmd += self.extra_args
        return cmd

    def _popen_kwargs(self) -> dict:
        kwargs: dict = {}
        if hasattr(subprocess, "CREATE_NO_WINDOW"):
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW  # type: ignore[attr-defined]
        return kwargs

    # ------------------------------------------------------------------ 解析
    @staticmethod
    def parse_json_file(json_path: Path) -> tuple[str, list[AsrSegment]]:
        data = json.loads(Path(json_path).read_text(encoding="utf-8"))
        detected = ""
        result = data.get("result")
        if isinstance(result, dict):
            detected = str(result.get("language") or "")
        segments: list[AsrSegment] = []
        transcription = data.get("transcription") or []
        for item in transcription:
            if not isinstance(item, dict):
                continue
            text = str(item.get("text") or "").strip()
            if not text:
                continue
            offsets = item.get("offsets") if isinstance(item.get("offsets"), dict) else {}
            if offsets:
                start = float(offsets.get("from", 0)) / 1000.0
                end = float(offsets.get("to", 0)) / 1000.0
            else:
                stamps = item.get("timestamps") if isinstance(item.get("timestamps"), dict) else {}
                start = _parse_whisper_timestamp(stamps.get("from", "0:0:0,0"))
                end = _parse_whisper_timestamp(stamps.get("to", "0:0:0,0"))
            segments.append(AsrSegment(t_start=start, t_end=end, text=text))
        return detected, segments

    # ------------------------------------------------------------------ 识别
    def transcribe(self, wav_path: str | Path, *, language: Optional[str] = None) -> tuple[str, list[AsrSegment]]:
        self.validate()
        wav16 = ensure_wav_16k_mono(wav_path)
        lang = language or self.language or "auto"
        # whisper.cpp 需要 ISO 639-1 语言代码（zh / en / ru），不接受 zh-CN / ru-RU
        if lang.lower() != "auto":
            lang = lang.replace("_", "-").split("-")[0].lower()
        with tempfile.TemporaryDirectory(prefix="amika_ng_whisper_") as tmp:
            prefix = Path(tmp) / "out"
            cmd = self.build_command(wav16, prefix, lang)
            try:
                proc = subprocess.run(
                    cmd, cwd=str(self.binary.parent), capture_output=True,
                    timeout=self.timeout_s, **self._popen_kwargs(),
                )
            except subprocess.TimeoutExpired as exc:
                raise AsrError("语音识别超时") from exc
            except OSError as exc:
                raise AsrUnavailable(f"无法启动 whisper.cpp：{exc}") from exc
            if proc.returncode != 0:
                detail = (proc.stderr or b"").decode("utf-8", errors="replace").strip()[-400:]
                raise AsrError(f"语音识别失败（退出码 {proc.returncode}）：{detail}")
            json_path = Path(str(prefix) + ".json")
            if json_path.is_file():
                detected, segs = self.parse_json_file(json_path)
                return self._normalize_script(detected, segs, lang)
            txt_path = Path(str(prefix) + ".txt")
            if txt_path.is_file():
                text = txt_path.read_text(encoding="utf-8", errors="replace").strip()
                segs = [AsrSegment(0.0, 0.0, line.strip()) for line in text.splitlines() if line.strip()]
                return self._normalize_script("", segs, lang)
            raise AsrError("语音识别没有产生输出文件")

    @staticmethod
    def _normalize_script(detected: str, segments: list[AsrSegment], lang: str) -> tuple[str, list[AsrSegment]]:
        """中文（含自动检测为 zh）统一转成简体，避免繁体字拉低中文转写与译文准确率。"""
        base = (detected or lang or "").strip().lower().replace("_", "-").split("-")[0]
        if base in ("zh", "cmn"):
            from .zhconv import to_simplified
            for seg in segments:
                seg.text = to_simplified(seg.text)
        return detected, segments


class TwoPassAsr:
    """两遍识别（高精度模式）：第一遍小模型快速出结果，第二遍大模型重识别整句并校正。

    - 文件级管线（transcribe）：直接用高精度大模型整段识别，异常（模型缺失 / 失败）自动退回小模型；
    - 实时管线（refine）：对每句音频先小模型出字幕，句末再用大模型重识别校正；
    - `model` 属性返回大模型路径，兼容既有日志 / 测试。
    """

    def __init__(self, fast: WhisperCppAsr, accurate: WhisperCppAsr):
        self.fast = fast
        self.accurate = accurate

    @property
    def model(self) -> Path:
        return self.accurate.model

    @property
    def accurate_available(self) -> bool:
        return bool(self.accurate and self.accurate.available())

    def transcribe(self, wav_path: str | Path, *, language: Optional[str] = None) -> tuple[str, list[AsrSegment]]:
        try:
            return self.accurate.transcribe(wav_path, language=language)
        except AsrUnavailable:
            return self.fast.transcribe(wav_path, language=language)

    def refine(self, wav_path: str | Path, *, language: Optional[str] = None) -> list[AsrSegment]:
        _detected, segments = self.accurate.transcribe(wav_path, language=language)
        return segments