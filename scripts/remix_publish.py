#!/usr/bin/env python3
"""笔记二创与可选发布。

默认只生成主题图、御姐旁白和成片，不上传。
发布必须同时给出 --publish --yes --account，并核对当前登录昵称。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable


TITLE_LIMIT = 20
DEFAULT_API = "http://localhost:18060"
DEFAULT_VISIBILITY = "公开可见"
VOICE_GENDER = "female"
VOICE_PITCH = 0.5  # Spark-TTS: low
VOICE_SPEED = 0.5  # Spark-TTS: low
HF_MIRROR = "https://hf-mirror.com"
SPARK_REPO = "mlx-community/Spark-TTS-0.5B-bf16"
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}
HASHTAG_RE = re.compile(r"#([^#\s]+?)(?:\[话题\])?#")
THEME_MARK = "_theme"


@dataclass
class RemixPlan:
    title: str
    content: str
    tags: list[str] = field(default_factory=list)
    overlay_title: str = ""
    overlay_subtitle: str = ""
    narration: str = ""
    visibility: str = DEFAULT_VISIBILITY
    is_ai_generated: bool = True  # 御姐旁白属于 AI 合成，发布时必须声明


def maybe_reexec_runtime() -> None:
    """系统 Python 通常没有 Pillow / mlx-audio，二创时切到专用 venv。"""
    if os.environ.get("XHS_REMIX_REEXEC") == "1":
        return
    try:
        import PIL  # noqa: F401
        return
    except ImportError:
        pass
    python = runtime_python()
    if not python.exists():
        return
    os.environ["XHS_REMIX_REEXEC"] = "1"
    os.execv(str(python), [str(python), str(Path(__file__).resolve()), *sys.argv[1:]])


def remix_home() -> Path:
    raw = os.environ.get("XHS_REMIX_HOME", "").strip()
    if raw:
        return Path(raw).expanduser()
    return Path.home() / ".cache" / "xiaohongshu-remix"


def calc_title_length(text: str) -> int:
    """与 pkg/xhsutil.CalcTitleLength 相同：非 ASCII 计 2，ASCII 计 1，再向上取整除以 2。"""
    byte_len = 0
    encoded = text.encode("utf-16-le")
    for i in range(0, len(encoded), 2):
        unit = int.from_bytes(encoded[i : i + 2], "little")
        byte_len += 2 if unit > 127 else 1
    return (byte_len + 1) // 2


def clip_title(text: str, limit: int = TITLE_LIMIT) -> str:
    text = re.sub(r"\s+", "", text.strip())
    text = text.rstrip("。.!！?？~～…·.")
    while text and calc_title_length(text) > limit:
        text = text[:-1]
    return text


def parse_content_txt(raw: str) -> tuple[str, str, list[str]]:
    lines = [line.rstrip() for line in raw.replace("\r\n", "\n").split("\n")]
    while lines and not lines[0].strip():
        lines.pop(0)
    title = lines[0].strip() if lines else ""
    body_lines = lines[1:] if lines else []
    tags: list[str] = []
    kept: list[str] = []
    for line in body_lines:
        found = HASHTAG_RE.findall(line)
        stripped = HASHTAG_RE.sub("", line).strip()
        tags.extend(found)
        if stripped:
            kept.append(stripped)
    # 去重且保持原顺序
    uniq_tags: list[str] = []
    for tag in tags:
        tag = tag.strip()
        if tag and tag not in uniq_tags:
            uniq_tags.append(tag)
    body = "\n".join(kept).strip()
    return title, body, uniq_tags


def first_sentence(text: str) -> str:
    text = re.sub(r"\s+", "", text.strip())
    if not text:
        return ""
    parts = re.split(r"[。！？!?]", text, maxsplit=1)
    return parts[0].strip()


def draft_narration(title: str, body: str) -> str:
    source = body or title
    sentences = [s.strip() for s in re.split(r"[。！？!?]", source) if s.strip()]
    spoken = "。".join(sentences[:2])
    if spoken and not spoken.endswith("。"):
        spoken += "。"
    if calc_title_length(spoken) > 36:
        spoken = clip_title(sentences[0] if sentences else title, 32)
        if spoken and not spoken.endswith("。"):
            spoken += "。"
    return spoken


def draft_plan(note_dir: Path, overrides: dict[str, Any] | None = None) -> RemixPlan:
    content_path = note_dir / "content.txt"
    raw = content_path.read_text(encoding="utf-8") if content_path.exists() else ""
    title, body, tags = parse_content_txt(raw)
    if not title:
        meta_path = note_dir / "meta.json"
        if meta_path.exists():
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            title = str(meta.get("title") or "").strip()
    if not title:
        title = note_dir.name
    title = clip_title(title)
    if not body:
        body = title
    overlay_title = clip_title(title, 12) or title
    overlay_subtitle = first_sentence(body) or title
    plan = RemixPlan(
        title=title,
        content=body,
        tags=tags,
        overlay_title=overlay_title,
        overlay_subtitle=overlay_subtitle,
        narration=draft_narration(title, body),
    )
    sidecar = note_dir / "remix.json"
    data: dict[str, Any] = {}
    if sidecar.exists():
        data.update(json.loads(sidecar.read_text(encoding="utf-8")))
    if overrides:
        data.update({k: v for k, v in overrides.items() if v not in (None, "", [])})
    return apply_overrides(plan, data)


def apply_overrides(plan: RemixPlan, data: dict[str, Any]) -> RemixPlan:
    if "title" in data and data["title"]:
        plan.title = clip_title(str(data["title"]))
    if "content" in data and data["content"]:
        plan.content = str(data["content"]).strip()
    if "tags" in data and data["tags"] is not None:
        tags = data["tags"]
        if isinstance(tags, str):
            tags = [t.strip() for t in re.split(r"[,，、\s]+", tags) if t.strip()]
        plan.tags = [str(t).lstrip("#") for t in tags if str(t).strip()]
    if data.get("overlay_title"):
        plan.overlay_title = str(data["overlay_title"]).strip()
    if data.get("overlay_subtitle"):
        plan.overlay_subtitle = str(data["overlay_subtitle"]).strip()
    if data.get("narration"):
        plan.narration = str(data["narration"]).strip()
    if data.get("visibility"):
        plan.visibility = str(data["visibility"]).strip()
    if "is_ai_generated" in data and data["is_ai_generated"] is not None:
        plan.is_ai_generated = bool(data["is_ai_generated"])
    if not plan.overlay_title:
        plan.overlay_title = clip_title(plan.title, 12) or plan.title
    if not plan.overlay_subtitle:
        plan.overlay_subtitle = first_sentence(plan.content) or plan.title
    if not plan.narration:
        plan.narration = draft_narration(plan.title, plan.content)
    return plan


def is_generated_file(path: Path) -> bool:
    stem = path.stem
    return THEME_MARK in stem or stem == "video_overlay" or stem.startswith("voice_")


def list_source_images(note_dir: Path) -> list[Path]:
    images = []
    for path in sorted(note_dir.iterdir()):
        if not path.is_file():
            continue
        if path.suffix.lower() not in IMAGE_SUFFIXES:
            continue
        if is_generated_file(path):
            continue
        images.append(path)
    return images


def find_source_video(note_dir: Path) -> Path | None:
    preferred = note_dir / "video.mp4"
    if preferred.exists():
        return preferred
    videos = [
        p
        for p in sorted(note_dir.iterdir())
        if p.is_file() and p.suffix.lower() in {".mp4", ".mov", ".m4v"} and not is_generated_file(p)
    ]
    return videos[0] if videos else None


def find_font() -> Path:
    candidates = [
        Path("/System/Library/Fonts/PingFang.ttc"),
        Path("/System/Library/Fonts/STHeiti Light.ttc"),
        Path("/System/Library/Fonts/Hiragino Sans GB.ttc"),
    ]
    assets = Path("/System/Library/AssetsV2")
    if assets.exists():
        candidates.extend(sorted(assets.glob("**/PingFang.ttc")))
    for path in candidates:
        if path.exists():
            return path
    raise FileNotFoundError("找不到中文字体，无法绘制主题文案")


def load_font(size: int, bold: bool = False):
    from PIL import ImageFont

    font_path = find_font()
    index = 0
    if font_path.suffix.lower() == ".ttc" and "PingFang" in font_path.name:
        index = 7 if bold else 3
    try:
        return ImageFont.truetype(str(font_path), size, index=index)
    except OSError:
        return ImageFont.truetype(str(font_path), size)


def open_image(path: Path):
    from PIL import Image

    img = Image.open(path)
    img.load()
    return img.convert("RGBA")


def make_overlay(width: int, height: int, title: str, subtitle: str, position: str = "top"):
    from PIL import Image, ImageDraw

    if position not in {"top", "bottom"}:
        raise ValueError(f"不支持的文案位置: {position}")

    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    band_h = max(int(height * 0.16), 80)
    if position == "top":
        for y in range(band_h):
            alpha = int(150 * (1 - y / band_h))
            draw.line([(0, y), (width, y)], fill=(20, 16, 14, alpha))
    else:
        for i in range(band_h):
            y = height - band_h + i
            alpha = int(150 * (i / band_h))
            draw.line([(0, y), (width, y)], fill=(20, 16, 14, alpha))

    title_size = max(int(width * 0.055), 28)
    sub_size = max(int(width * 0.032), 18)
    title_font = load_font(title_size, bold=True)
    sub_font = load_font(sub_size, bold=False)
    gap = int(height * 0.012)
    margin = int(height * 0.035)

    def text_size(text: str, font) -> tuple[int, int]:
        bbox = draw.textbbox((0, 0), text, font=font)
        return bbox[2] - bbox[0], bbox[3] - bbox[1]

    def center_text(text: str, font, y: int, fill: tuple[int, int, int, int]) -> int:
        tw, th = text_size(text, font)
        x = max((width - tw) // 2, 12)
        draw.text((x, y), text, font=font, fill=fill)
        return th

    _, title_h = text_size(title, title_font)
    sub_h = text_size(subtitle, sub_font)[1] if subtitle else 0
    block_h = title_h + ((gap + sub_h) if subtitle else 0)
    if position == "top":
        top = margin
    else:
        top = height - margin - block_h

    used = center_text(title, title_font, top, (255, 248, 240, 240))
    if subtitle:
        center_text(subtitle, sub_font, top + used + gap, (255, 236, 220, 230))
    return img


def overlay_image(src: Path, dest: Path, title: str, subtitle: str) -> None:
    from PIL import Image

    base = open_image(src)
    overlay = make_overlay(base.width, base.height, title, subtitle)
    out = Image.alpha_composite(base, overlay).convert("RGB")
    dest.parent.mkdir(parents=True, exist_ok=True)
    out.save(dest, format="JPEG", quality=92)


def run_cmd(cmd: list[str], log_path: Path | None = None) -> None:
    if log_path:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("w", encoding="utf-8") as log:
            proc = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, check=False)
    else:
        proc = subprocess.run(cmd, check=False)
    if proc.returncode != 0:
        detail = f"，日志: {log_path}" if log_path else ""
        raise RuntimeError(f"命令失败 ({proc.returncode}): {' '.join(cmd)}{detail}")


def ffprobe_json(path: Path) -> dict[str, Any]:
    proc = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_streams",
            "-show_format",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe 失败: {path}\n{proc.stderr}")
    return json.loads(proc.stdout)


def video_size(path: Path) -> tuple[int, int]:
    info = ffprobe_json(path)
    for stream in info.get("streams", []):
        if stream.get("codec_type") == "video":
            return int(stream["width"]), int(stream["height"])
    raise RuntimeError(f"视频没有画面轨: {path}")


def video_has_audio(path: Path) -> bool:
    info = ffprobe_json(path)
    return any(stream.get("codec_type") == "audio" for stream in info.get("streams", []))


def runtime_python() -> Path:
    return remix_home() / "venv" / "bin" / "python"


def spark_model_dir() -> Path:
    return remix_home() / "models" / "Spark-TTS-0.5B-bf16"


def generate_yujie_voice(text: str, out_wav: Path) -> Path:
    python = runtime_python()
    model = spark_model_dir()
    if not python.exists() or not (model / "config.json").exists():
        raise RuntimeError("御姐配音环境未就绪，请先运行: python3 scripts/remix_publish.py --setup")
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    work = out_wav.parent / "tts_raw"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    env = os.environ.copy()
    env.setdefault("HF_ENDPOINT", HF_MIRROR)
    cmd = [
        str(python.parent / "mlx_audio.tts.generate"),
        "--model",
        str(model),
        "--text",
        text,
        "--gender",
        VOICE_GENDER,
        "--pitch",
        str(VOICE_PITCH),
        "--speed",
        str(VOICE_SPEED),
        "--lang_code",
        "zh",
        "--output_path",
        str(work),
        "--file_prefix",
        "yujie",
    ]
    proc = subprocess.run(cmd, env=env, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"御姐配音失败:\n{proc.stdout}\n{proc.stderr}")
    wavs = sorted(work.glob("yujie_*.wav"))
    if not wavs:
        raise RuntimeError("御姐配音没有生成 wav")
    shutil.copy2(wavs[0], out_wav)
    shutil.rmtree(work, ignore_errors=True)
    return out_wav


def mix_video(src: Path, overlay_png: Path, voice_wav: Path, dest: Path, log_path: Path) -> None:
    has_audio = video_has_audio(src)
    if has_audio:
        filter_complex = (
            "[0:v][1:v]overlay=0:0:format=auto[v];"
            "[0:a]volume=0.16[bg];"
            "[2:a]aresample=44100,adelay=400|400,volume=2.2[vo];"
            "[bg][vo]amix=inputs=2:duration=first:dropout_transition=0,alimiter=limit=0.95[a]"
        )
        cmd = [
            "ffmpeg",
            "-y",
            "-i",
            str(src),
            "-i",
            str(overlay_png),
            "-i",
            str(voice_wav),
            "-filter_complex",
            filter_complex,
            "-map",
            "[v]",
            "-map",
            "[a]",
        ]
    else:
        filter_complex = (
            "[0:v][1:v]overlay=0:0:format=auto[v];"
            "[2:a]aresample=44100,adelay=400|400,volume=2.2,alimiter=limit=0.95[a]"
        )
        cmd = [
            "ffmpeg",
            "-y",
            "-i",
            str(src),
            "-i",
            str(overlay_png),
            "-i",
            str(voice_wav),
            "-filter_complex",
            filter_complex,
            "-map",
            "[v]",
            "-map",
            "[a]",
            "-shortest",
        ]
    cmd += [
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "20",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "160k",
        "-movflags",
        "+faststart",
        str(dest),
    ]
    run_cmd(cmd, log_path)


def write_plan_files(note_dir: Path, plan: RemixPlan) -> None:
    (note_dir / "remix.json").write_text(
        json.dumps(asdict(plan), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    body = plan.content.strip()
    (note_dir / "content_remix.txt").write_text(
        f"{plan.title}\n\n{body}\n",
        encoding="utf-8",
    )


def remix_note(note_dir: Path, plan: RemixPlan) -> dict[str, Any]:
    note_dir = note_dir.resolve()
    if not note_dir.is_dir():
        raise FileNotFoundError(f"笔记目录不存在: {note_dir}")
    images = list_source_images(note_dir)
    video = find_source_video(note_dir)
    if not images and not video:
        raise RuntimeError(f"目录里没有可二创的图片或视频: {note_dir}")

    write_plan_files(note_dir, plan)
    themed_images: list[str] = []
    for src in images:
        dest = note_dir / f"{src.stem}{THEME_MARK}.jpg"
        overlay_image(src, dest, plan.overlay_title, plan.overlay_subtitle)
        themed_images.append(str(dest))

    result: dict[str, Any] = {
        "note_dir": str(note_dir),
        "plan": asdict(plan),
        "images": themed_images,
        "video": None,
        "voice": None,
    }

    if video:
        width, height = video_size(video)
        overlay_png = note_dir / "video_overlay.png"
        make_overlay(width, height, plan.overlay_title, plan.overlay_subtitle, position="bottom").save(overlay_png)
        voice_wav = note_dir / "voice_yujie.wav"
        generate_yujie_voice(plan.narration, voice_wav)
        voice_mp3 = note_dir / "voice_yujie.mp3"
        run_cmd(
            ["ffmpeg", "-y", "-i", str(voice_wav), "-codec:a", "libmp3lame", "-q:a", "2", str(voice_mp3)],
            note_dir / "voice_encode.log",
        )
        dest_video = note_dir / "video_theme.mp4"
        mix_video(video, overlay_png, voice_wav, dest_video, note_dir / "video_encode.log")
        overlay_png.unlink(missing_ok=True)
        voice_wav.unlink(missing_ok=True)
        (note_dir / "video_encode.log").unlink(missing_ok=True)
        (note_dir / "voice_encode.log").unlink(missing_ok=True)
        result["video"] = str(dest_video)
        result["voice"] = str(voice_mp3)
    return result


def api_request(base: str, method: str, path: str, payload: dict[str, Any] | None = None, timeout: int = 30) -> dict[str, Any]:
    data = None
    headers = {"Accept": "application/json"}
    token = os.environ.get("AUTH_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(base.rstrip("/") + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"API {path} HTTP {exc.code}: {raw}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"无法连接 MCP 服务 {base}: {exc}") from exc
    return json.loads(raw) if raw else {}


def current_username(base: str) -> str:
    result = api_request(base, "GET", "/api/v1/login/status", timeout=40)
    data = result.get("data") or {}
    if not data.get("is_logged_in"):
        raise RuntimeError("MCP 未登录，先扫码登录再发布")
    username = str(data.get("username") or "").strip()
    if not username:
        raise RuntimeError("已登录但读不到账号昵称")
    return username


def publish_note(note_dir: Path, plan: RemixPlan, account: str, api_base: str, retries: int = 1) -> dict[str, Any]:
    username = current_username(api_base)
    if username != account:
        raise RuntimeError(f"当前登录账号是 {username}，不是指定的 {account}")

    video = note_dir / "video_theme.mp4"
    images = [
        src.with_name(f"{src.stem}{THEME_MARK}.jpg")
        for src in list_source_images(note_dir)
        if src.with_name(f"{src.stem}{THEME_MARK}.jpg").exists()
    ]
    last_error: Exception | None = None
    attempts = max(retries, 0) + 1
    for attempt in range(1, attempts + 1):
        try:
            if video.exists():
                payload = {
                    "title": plan.title,
                    "content": plan.content,
                    "video": str(video.resolve()),
                    "tags": plan.tags,
                    "visibility": plan.visibility,
                    "is_original": False,
                    "is_ai_generated": plan.is_ai_generated,
                }
                result = api_request(api_base, "POST", "/api/v1/publish_video", payload, timeout=180)
            else:
                if not images:
                    raise RuntimeError("没有可发布的主题图或成片，先执行二创")
                payload = {
                    "title": plan.title,
                    "content": plan.content,
                    "images": [str(p.resolve()) for p in images],
                    "tags": plan.tags,
                    "visibility": plan.visibility,
                    "is_original": False,
                    "is_ai_generated": plan.is_ai_generated,
                }
                result = api_request(api_base, "POST", "/api/v1/publish", payload, timeout=180)
            if not result.get("success"):
                raise RuntimeError(result.get("error") or result.get("message") or str(result))
            return result
        except Exception as exc:  # noqa: BLE001 - 发布失败需要按次数重试
            last_error = exc
            if attempt >= attempts:
                break
            time.sleep(8)
    raise RuntimeError(f"发布失败: {last_error}")


def copy_tree_if_missing(src: Path, dest: Path) -> None:
    if dest.exists() or not src.exists():
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, dest)


def setup_runtime() -> None:
    home = remix_home()
    home.mkdir(parents=True, exist_ok=True)
    python311 = shutil.which("python3.11") or str(Path.home() / ".local/bin/python3.11")
    if not Path(python311).exists():
        raise RuntimeError("需要 python3.11 才能安装 mlx-audio")
    venv = home / "venv"
    if not (venv / "bin" / "python").exists():
        run_cmd([python311, "-m", "venv", str(venv)])
    pip = str(venv / "bin" / "pip")
    run_cmd([pip, "install", "-U", "pip"])
    run_cmd(
        [
            pip,
            "install",
            "-i",
            "https://pypi.org/simple",
            "mlx-audio==0.6.13",
            "soxr",
            "librosa",
            "pillow",
        ]
    )

    model = spark_model_dir()
    if not (model / "config.json").exists():
        legacy = Path("/tmp/xhs_preview_003/models/Spark-TTS-0.5B-bf16")
        copy_tree_if_missing(legacy, model)
    if not (model / "config.json").exists():
        hf = shutil.which("hf") or str(Path.home() / "miniforge3/bin/hf")
        env = os.environ.copy()
        env["HF_ENDPOINT"] = HF_MIRROR
        model.parent.mkdir(parents=True, exist_ok=True)
        proc = subprocess.run(
            [hf, "download", SPARK_REPO, "--local-dir", str(model)],
            env=env,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError("下载 Spark-TTS 模型失败")
    print(f"二创环境已就绪: {home}")


def print_preview(result: dict[str, Any]) -> None:
    plan = result["plan"]
    print("二创完成，尚未发布。")
    print(f"目录: {result['note_dir']}")
    print(f"标题: {plan['title']}")
    print(f"正文: {plan['content']}")
    print(f"话题: {'、'.join(plan['tags']) if plan['tags'] else '（无）'}")
    print(f"画面文案: {plan['overlay_title']} / {plan['overlay_subtitle']}")
    print(f"旁白: {plan['narration']}")
    print(f"AI声明: {'含AI合成内容' if plan.get('is_ai_generated') else '不声明'}")
    if result.get("images"):
        print("主题图:")
        for path in result["images"]:
            print(f"  {path}")
    if result.get("video"):
        print(f"成片: {result['video']}")
        print(f"旁白音频: {result['voice']}")
    print("确认文案、画面和声音后，再加 --publish --yes --account <昵称> 上传。")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="对下载笔记做二创，可选发布到小红书")
    parser.add_argument("note_dir", nargs="?", help="笔记目录，需包含 content.txt 以及图片或 video.mp4")
    parser.add_argument("--setup", action="store_true", help="安装御姐配音环境和模型")
    parser.add_argument("--title", help="覆盖标题")
    parser.add_argument("--content", help="覆盖正文")
    parser.add_argument("--tags", help="覆盖话题，逗号分隔")
    parser.add_argument("--overlay-title", dest="overlay_title", help="画面主文案")
    parser.add_argument("--overlay-subtitle", dest="overlay_subtitle", help="画面副文案")
    parser.add_argument("--narration", help="视频旁白，固定使用御姐风")
    parser.add_argument("--visibility", default=None, help="公开可见 / 仅自己可见 / 仅互关好友可见")
    parser.add_argument("--publish", action="store_true", help="二创完成后发布")
    parser.add_argument("--yes", action="store_true", help="确认发布内容和账号")
    parser.add_argument("--account", help="目标账号昵称，必须与当前登录一致")
    parser.add_argument("--api", default=DEFAULT_API, help="MCP HTTP 地址")
    parser.add_argument("--retries", type=int, default=1, help="发布失败后的重试次数")
    parser.add_argument("--skip-remix", action="store_true", help="跳过二创，直接发布已有成片")
    return parser


def main(argv: Iterable[str] | None = None, reexec: bool = False) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        if args.setup:
            setup_runtime()
            if not args.note_dir:
                return 0
        if not args.note_dir:
            parser.error("请提供笔记目录，或只使用 --setup")
        if reexec and not args.skip_remix:
            maybe_reexec_runtime()
            try:
                import PIL  # noqa: F401
            except ImportError as exc:
                raise RuntimeError("缺少 Pillow，请先运行: python3 scripts/remix_publish.py --setup") from exc
        note_dir = Path(args.note_dir).expanduser().resolve()
        overrides = {
            "title": args.title,
            "content": args.content,
            "tags": args.tags,
            "overlay_title": args.overlay_title,
            "overlay_subtitle": args.overlay_subtitle,
            "narration": args.narration,
            "visibility": args.visibility,
        }
        plan = draft_plan(note_dir, overrides)
        if args.skip_remix:
            result = {
                "note_dir": str(note_dir),
                "plan": asdict(plan),
                "images": [
                    str(src.with_name(f"{src.stem}{THEME_MARK}.jpg"))
                    for src in list_source_images(note_dir)
                    if src.with_name(f"{src.stem}{THEME_MARK}.jpg").exists()
                ],
                "video": str(note_dir / "video_theme.mp4") if (note_dir / "video_theme.mp4").exists() else None,
                "voice": str(note_dir / "voice_yujie.mp3") if (note_dir / "voice_yujie.mp3").exists() else None,
            }
        else:
            result = remix_note(note_dir, plan)
        print_preview(result)
        if not args.publish:
            return 0
        if not args.yes or not args.account:
            raise RuntimeError("发布需要同时提供 --publish --yes --account <昵称>")
        published = publish_note(note_dir, plan, args.account, args.api, retries=args.retries)
        print("发布成功:")
        print(json.dumps(published, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:  # noqa: BLE001 - CLI 统一出口
        print(f"失败: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(reexec=True))
