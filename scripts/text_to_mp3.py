#!/usr/bin/env python3
"""把文字转成本地 MP3。

默认使用御姐音色。传入 --ref-audio 时，按参考音频克隆音色。
只生成文件，不上传。
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Iterable


HF_MIRROR = "https://hf-mirror.com"
VOICE_GENDER = "female"
VOICE_PITCH = 0.5
VOICE_SPEED = 0.5
PITCH_SPEED_LEVELS = {0.0, 0.5, 1.0, 1.5, 2.0}
REF_SUFFIXES = {".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".mp4", ".mov"}
REF_SECONDS = 6  # Spark-TTS 用约 6 秒参考音频提取音色；过长会导致解码失败


def remix_home() -> Path:
    raw = os.environ.get("XHS_REMIX_HOME", "").strip()
    if raw:
        return Path(raw).expanduser()
    return Path.home() / ".cache" / "xiaohongshu-remix"


def runtime_bin(name: str) -> Path:
    return remix_home() / "venv" / "bin" / name


def spark_model_dir() -> Path:
    return remix_home() / "models" / "Spark-TTS-0.5B-bf16"


def require_runtime() -> None:
    python = runtime_bin("python")
    tts = runtime_bin("mlx_audio.tts.generate")
    model = spark_model_dir()
    if not python.exists() or not tts.exists() or not (model / "config.json").exists():
        raise RuntimeError("配音环境未就绪，请先运行: python3 scripts/remix_publish.py --setup")
    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        raise RuntimeError("找不到 ffmpeg / ffprobe，无法转换参考音频或导出 MP3")


def read_text(text: str | None, text_file: str | None) -> str:
    if text and text_file:
        raise RuntimeError("请只提供一段文字，或只提供 --text-file")
    if text_file:
        raw = Path(text_file).expanduser().read_text(encoding="utf-8")
    elif text:
        raw = text
    elif not sys.stdin.isatty():
        raw = sys.stdin.read()
    else:
        raise RuntimeError("请提供要朗读的文字，或使用 --text-file")
    cleaned = raw.strip()
    if not cleaned:
        raise RuntimeError("朗读文字不能为空")
    return cleaned


def resolve_out_path(raw: str | None) -> Path:
    path = Path(raw).expanduser() if raw else Path("speech.mp3")
    if path.suffix.lower() != ".mp3":
        path = path.with_suffix(".mp3")
    return path.resolve()


def validate_ref_audio(path: Path) -> Path:
    path = path.expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"参考音频不存在: {path}")
    if path.suffix.lower() not in REF_SUFFIXES:
        raise RuntimeError(f"不支持的参考音频格式: {path.suffix}")
    return path


def validate_pitch_speed(pitch: float, speed: float) -> None:
    if pitch not in PITCH_SPEED_LEVELS:
        raise RuntimeError("pitch 只能是 0.0 / 0.5 / 1.0 / 1.5 / 2.0")
    if speed not in PITCH_SPEED_LEVELS:
        raise RuntimeError("speed 只能是 0.0 / 0.5 / 1.0 / 1.5 / 2.0")


def run_cmd(cmd: list[str], env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(cmd, env=env, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        detail = (proc.stdout or "") + (proc.stderr or "")
        raise RuntimeError(f"命令失败 ({proc.returncode}): {' '.join(cmd)}\n{detail}".strip())
    return proc


def prepare_ref_wav(src: Path, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    # 去掉开头静音后截取前 6 秒，避免整段长录音把克隆解码撑坏。
    run_cmd(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(src),
            "-af",
            f"silenceremove=start_periods=1:start_duration=0.15:start_threshold=-40dB,atrim=duration={REF_SECONDS},asetpts=N/SR/TB",
            "-ac",
            "1",
            "-ar",
            "16000",
            str(dest),
        ]
    )
    duration = probe_duration(dest)
    if duration < 2:
        raise RuntimeError("参考音频有效人声不足 2 秒，请换一段更长、更干净的录音")
    return dest


def probe_duration(path: Path) -> float:
    proc = run_cmd(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=nw=1:nk=1",
            str(path),
        ]
    )
    try:
        return float(proc.stdout.strip())
    except ValueError as exc:
        raise RuntimeError(f"无法读取音频时长: {path}") from exc


def tts_env() -> dict[str, str]:
    env = os.environ.copy()
    env.setdefault("HF_ENDPOINT", HF_MIRROR)
    # 本地模型已就绪时避免再访问模型仓库。
    if (spark_model_dir() / "config.json").exists():
        env.setdefault("HF_HUB_OFFLINE", "1")
    return env


def build_tts_cmd(
    text: str,
    work: Path,
    *,
    ref_wav: Path | None = None,
    ref_text: str | None = None,
    gender: str = VOICE_GENDER,
    pitch: float = VOICE_PITCH,
    speed: float = VOICE_SPEED,
) -> list[str]:
    cmd = [
        str(runtime_bin("mlx_audio.tts.generate")),
        "--model",
        str(spark_model_dir()),
        "--text",
        text,
        "--lang_code",
        "zh",
        "--output_path",
        str(work),
        "--file_prefix",
        "speech",
        "--join_audio",
    ]
    if ref_wav is not None:
        cmd += ["--ref_audio", str(ref_wav)]
        if ref_text:
            cmd += ["--ref_text", ref_text]
        return cmd
    cmd += [
        "--gender",
        gender,
        "--pitch",
        str(pitch),
        "--speed",
        str(speed),
    ]
    return cmd


def collect_wavs(work: Path) -> list[Path]:
    joined = work / "speech.wav"
    if joined.exists():
        return [joined]
    wavs = sorted(work.glob("speech_*.wav"))
    if not wavs:
        wavs = sorted(work.glob("*.wav"))
    if not wavs:
        raise RuntimeError("配音没有生成 wav")
    return wavs


def concat_wavs(wavs: list[Path], dest: Path) -> Path:
    if len(wavs) == 1:
        shutil.copy2(wavs[0], dest)
        return dest
    list_file = dest.with_suffix(".concat.txt")
    lines = [f"file '{path.resolve()}'" for path in wavs]
    list_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        run_cmd(
            [
                "ffmpeg",
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(list_file),
                "-c",
                "copy",
                str(dest),
            ]
        )
    finally:
        list_file.unlink(missing_ok=True)
    return dest


def wav_to_mp3(src: Path, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    run_cmd(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(src),
            "-codec:a",
            "libmp3lame",
            "-q:a",
            "2",
            str(dest),
        ]
    )
    return dest


def synthesize(
    text: str,
    out_mp3: Path,
    *,
    ref_audio: Path | None = None,
    ref_text: str | None = None,
    gender: str = VOICE_GENDER,
    pitch: float = VOICE_PITCH,
    speed: float = VOICE_SPEED,
    keep_wav: bool = False,
) -> Path:
    require_runtime()
    if gender not in {"female", "male"}:
        raise RuntimeError("gender 只能是 female 或 male")
    validate_pitch_speed(pitch, speed)

    with tempfile.TemporaryDirectory(prefix="xhs-tts-") as tmp:
        work = Path(tmp)
        ref_wav = None
        if ref_audio is not None:
            ref_wav = prepare_ref_wav(validate_ref_audio(ref_audio), work / "ref.wav")
        cmd = build_tts_cmd(
            text,
            work / "tts",
            ref_wav=ref_wav,
            ref_text=ref_text,
            gender=gender,
            pitch=pitch,
            speed=speed,
        )
        (work / "tts").mkdir(parents=True, exist_ok=True)
        run_cmd(cmd, env=tts_env())
        wav_path = work / "speech.wav"
        concat_wavs(collect_wavs(work / "tts"), wav_path)
        wav_to_mp3(wav_path, out_mp3)
        if keep_wav:
            shutil.copy2(wav_path, out_mp3.with_suffix(".wav"))
    return out_mp3


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="把文字转成本地 MP3，可选按参考音频克隆音色")
    parser.add_argument("text", nargs="?", help="要朗读的文字")
    parser.add_argument("--text-file", help="从文本文件读取朗读内容")
    parser.add_argument("-o", "--out", help="输出 MP3 路径，默认 ./speech.mp3")
    parser.add_argument("--ref-audio", help="参考音频。提供后按该音色克隆，忽略性别和快慢高低")
    parser.add_argument("--ref-text", help="参考音频开头约 6 秒对应的文字稿，能提高克隆稳定性")
    parser.add_argument("--gender", default=VOICE_GENDER, choices=["female", "male"], help="无参考音频时的音色性别")
    parser.add_argument("--pitch", type=float, default=VOICE_PITCH, help="无参考音频时的音高档位")
    parser.add_argument("--speed", type=float, default=VOICE_SPEED, help="无参考音频时的语速档位")
    parser.add_argument("--keep-wav", action="store_true", help="同时保留同名 wav")
    return parser


def main(argv: Iterable[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        text = read_text(args.text, args.text_file)
        out_mp3 = resolve_out_path(args.out)
        ref_audio = Path(args.ref_audio) if args.ref_audio else None
        if ref_audio is not None:
            print("模式: 克隆参考音频")
        else:
            print(f"模式: 可控音色 gender={args.gender} pitch={args.pitch} speed={args.speed}")
        synthesize(
            text,
            out_mp3,
            ref_audio=ref_audio,
            ref_text=args.ref_text,
            gender=args.gender,
            pitch=args.pitch,
            speed=args.speed,
            keep_wav=args.keep_wav,
        )
        print(f"已生成: {out_mp3}")
        if args.keep_wav:
            print(f"已生成: {out_mp3.with_suffix('.wav')}")
        return 0
    except Exception as exc:  # noqa: BLE001 - CLI 统一出口
        print(f"失败: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
