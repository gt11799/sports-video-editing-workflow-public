#!/usr/bin/env python3
"""High-recall video highlight candidate selector.

Inputs one video and writes:
- highlights.json
- contact_sheets/candidate_XX.jpg
- preview.mp4
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont


@dataclass
class AnalysisConfig:
    sample_interval: float = 0.5
    pre_roll: float = 3.0
    post_roll: float = 3.0
    merge_gap: float = 5.0
    min_candidate_duration: float = 2.0
    motion_percentile: float = 68.0
    audio_percentile: float = 72.0
    min_motion_norm: float = 0.18
    min_audio_norm: float = 0.18
    score_threshold: float = 0.50
    motion_weight: float = 0.50
    audio_weight: float = 0.30
    duration_weight: float = 0.20
    contact_sheet_rows: int = 3
    contact_sheet_cols: int = 3
    contact_sheet_width: int = 1440
    preview_video_height: int = 720
    preview_crf: int = 21
    max_preview_candidates: int = 80
    opencv_extra_path: str = ""


@dataclass
class CandidatePoint:
    t: float
    motion: float
    audio: float


def parse_scalar(value: str) -> Any:
    value = value.strip()
    if value == "":
        return ""
    lower = value.lower()
    if lower in {"true", "false"}:
        return lower == "true"
    if (value.startswith('"') and value.endswith('"')) or (
        value.startswith("'") and value.endswith("'")
    ):
        return value[1:-1]
    try:
        if any(ch in value for ch in [".", "e", "E"]):
            return float(value)
        return int(value)
    except ValueError:
        return value


def load_config(path: Path) -> AnalysisConfig:
    text = path.read_text(encoding="utf-8")
    try:
        import yaml  # type: ignore

        raw = yaml.safe_load(text) or {}
    except Exception:
        raw: dict[str, Any] = {}
        for line in text.splitlines():
            line = line.split("#", 1)[0].strip()
            if not line or ":" not in line:
                continue
            key, value = line.split(":", 1)
            raw[key.strip()] = parse_scalar(value)
    known = {field.name for field in AnalysisConfig.__dataclass_fields__.values()}
    clean = {k: v for k, v in raw.items() if k in known}
    return AnalysisConfig(**clean)


def require_binary(name: str) -> None:
    if shutil.which(name) is None:
        raise SystemExit(f"Missing required binary: {name}. Install ffmpeg first.")


def import_cv2(extra_path: str):
    if extra_path:
        sys.path.insert(0, extra_path)
    try:
        import cv2  # type: ignore

        return cv2
    except Exception as exc:
        raise SystemExit(
            "OpenCV is required for motion analysis. Install it with:\n"
            "  python3 -m pip install opencv-python-headless\n"
            "Or set opencv_extra_path in config.yaml / pass --extra-python-path.\n"
            f"Import error: {exc}"
        )


def run(cmd: list[str], *, capture: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        check=True,
        text=not capture,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None,
    )


def ffprobe_duration(video: Path) -> float:
    proc = run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(video),
        ],
        capture=True,
    )
    return float((proc.stdout or "0").strip())


def analyze_motion(video: Path, cfg: AnalysisConfig, cv2) -> list[tuple[float, float]]:
    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened():
        raise SystemExit(f"Could not open video with OpenCV: {video}")

    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    duration = frame_count / fps if frame_count else ffprobe_duration(video)
    sample_times = np.arange(0.0, max(0.0, duration), cfg.sample_interval)
    motion: list[tuple[float, float]] = []
    prev_gray = None

    for t in sample_times:
        cap.set(cv2.CAP_PROP_POS_MSEC, float(t * 1000.0))
        ok, frame = cap.read()
        if not ok:
            continue
        small = cv2.resize(frame, (320, 180), interpolation=cv2.INTER_AREA)
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        if prev_gray is None:
            value = 0.0
        else:
            diff = cv2.absdiff(gray, prev_gray)
            value = float(np.mean(diff) / 255.0)
        motion.append((round(float(t), 3), value))
        prev_gray = gray

    cap.release()
    return motion


def analyze_audio(video: Path, duration: float, cfg: AnalysisConfig) -> list[tuple[float, float]]:
    sample_rate = 16000
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-i",
        str(video),
        "-vn",
        "-ac",
        "1",
        "-ar",
        str(sample_rate),
        "-f",
        "s16le",
        "-",
    ]
    try:
        proc = subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except subprocess.CalledProcessError:
        return [(round(float(t), 3), 0.0) for t in np.arange(0, duration, cfg.sample_interval)]

    audio = np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32)
    if audio.size == 0:
        return [(round(float(t), 3), 0.0) for t in np.arange(0, duration, cfg.sample_interval)]
    audio = np.abs(audio) / 32768.0
    window = max(1, int(sample_rate * cfg.sample_interval))
    values: list[tuple[float, float]] = []
    for idx, start in enumerate(range(0, audio.size, window)):
        chunk = audio[start : start + window]
        if chunk.size == 0:
            continue
        t = idx * cfg.sample_interval
        values.append((round(float(t), 3), float(np.percentile(chunk, 98))))
    return values


def percentile_normalize(values: list[float], percentile: float) -> list[float]:
    if not values:
        return []
    arr = np.asarray(values, dtype=np.float32)
    floor = float(np.percentile(arr, 20))
    ceiling = float(np.percentile(arr, percentile))
    if ceiling <= floor:
        ceiling = float(np.max(arr)) or 1.0
    denom = max(ceiling - floor, 1e-6)
    return [float(np.clip((v - floor) / denom, 0.0, 1.5)) for v in values]


def combine_points(
    motion: list[tuple[float, float]], audio: list[tuple[float, float]]
) -> list[CandidatePoint]:
    audio_by_time = {round(t, 3): v for t, v in audio}
    points = []
    for t, m in motion:
        points.append(CandidatePoint(t=t, motion=m, audio=audio_by_time.get(round(t, 3), 0.0)))
    return points


def merge_segments(segments: list[dict[str, Any]], max_gap: float) -> list[dict[str, Any]]:
    if not segments:
        return []
    segments = sorted(segments, key=lambda item: item["start"])
    merged = [dict(segments[0])]
    for seg in segments[1:]:
        last = merged[-1]
        if seg["start"] - last["end"] <= max_gap:
            last["end"] = max(last["end"], seg["end"])
            last["score"] = max(float(last["score"]), float(seg["score"]))
            reasons = list(dict.fromkeys([*last.get("reason", []), *seg.get("reason", [])]))
            last["reason"] = reasons
        else:
            merged.append(dict(seg))
    return merged


def build_candidates(
    points: list[CandidatePoint], duration: float, cfg: AnalysisConfig
) -> list[dict[str, Any]]:
    if not points:
        return []
    motion_norm = percentile_normalize([p.motion for p in points], cfg.motion_percentile)
    audio_norm = percentile_normalize([p.audio for p in points], cfg.audio_percentile)

    raw_segments: list[dict[str, Any]] = []
    active_start = None
    active_scores: list[float] = []
    active_reasons: list[str] = []

    for point, mn, an in zip(points, motion_norm, audio_norm):
        duration_bonus = min(1.0, len(active_scores) * cfg.sample_interval / 6.0)
        score = cfg.motion_weight * mn + cfg.audio_weight * an + cfg.duration_weight * duration_bonus
        reasons = []
        if mn >= cfg.min_motion_norm:
            reasons.append("high_motion")
        if an >= cfg.min_audio_norm:
            reasons.append("audio_peak")
        is_hot = bool(reasons) and score >= cfg.score_threshold

        if is_hot:
            if active_start is None:
                active_start = point.t
            active_scores.append(score)
            active_reasons.extend(reasons)
        elif active_start is not None:
            end = point.t + cfg.sample_interval
            if end - active_start >= cfg.min_candidate_duration:
                raw_segments.append(
                    {
                        "start": max(0.0, active_start - cfg.pre_roll),
                        "end": min(duration, end + cfg.post_roll),
                        "score": round(max(active_scores), 4),
                        "reason": sorted(set(active_reasons)),
                    }
                )
            active_start = None
            active_scores = []
            active_reasons = []

    if active_start is not None:
        end = min(duration, points[-1].t + cfg.sample_interval)
        if end - active_start >= cfg.min_candidate_duration:
            raw_segments.append(
                {
                    "start": max(0.0, active_start - cfg.pre_roll),
                    "end": min(duration, end + cfg.post_roll),
                    "score": round(max(active_scores), 4),
                    "reason": sorted(set(active_reasons)),
                }
            )

    merged = merge_segments(raw_segments, cfg.merge_gap)
    for idx, seg in enumerate(merged, 1):
        seg["id"] = idx
        seg["start"] = round(float(seg["start"]), 3)
        seg["end"] = round(float(seg["end"]), 3)
        seg["duration"] = round(seg["end"] - seg["start"], 3)
        if seg["duration"] >= 10 and "longer_activity" not in seg["reason"]:
            seg["reason"].append("longer_activity")
    return merged[: cfg.max_preview_candidates]


def draw_label(img: Image.Image, text: str) -> None:
    draw = ImageDraw.Draw(img, "RGBA")
    font = ImageFont.load_default()
    draw.rectangle([0, 0, 220, 28], fill=(0, 0, 0, 170))
    draw.text((8, 8), text, fill=(255, 255, 255, 255), font=font)


def make_contact_sheet(video: Path, candidate: dict[str, Any], out_path: Path, cfg: AnalysisConfig) -> None:
    rows, cols = cfg.contact_sheet_rows, cfg.contact_sheet_cols
    count = rows * cols
    start, end = float(candidate["start"]), float(candidate["end"])
    last_time = max(start, end - 0.35)
    times = np.linspace(start, last_time, count)
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        frames = []
        for idx, t in enumerate(times, 1):
            frame = tmp / f"frame_{idx:02d}.png"
            try:
                run(
                    [
                        "ffmpeg",
                        "-y",
                        "-v",
                        "error",
                        "-ss",
                        f"{t:.3f}",
                        "-i",
                        str(video),
                        "-frames:v",
                        "1",
                        str(frame),
                    ]
                )
            except subprocess.CalledProcessError:
                continue
            if frame.exists() and frame.stat().st_size > 0:
                frames.append((t, Image.open(frame).convert("RGB")))
        if not frames:
            return
        cell_w = cfg.contact_sheet_width // cols
        cell_h = int(cell_w * frames[0][1].height / frames[0][1].width)
        sheet = Image.new("RGB", (cell_w * cols, cell_h * rows), (18, 18, 18))
        for idx, (t, img) in enumerate(frames):
            img.thumbnail((cell_w, cell_h), Image.Resampling.LANCZOS)
            canvas = Image.new("RGB", (cell_w, cell_h), (18, 18, 18))
            canvas.paste(img, ((cell_w - img.width) // 2, (cell_h - img.height) // 2))
            draw_label(canvas, f"{candidate['id']:02d}  {t:.1f}s")
            x = (idx % cols) * cell_w
            y = (idx // cols) * cell_h
            sheet.paste(canvas, (x, y))
        out_path.parent.mkdir(parents=True, exist_ok=True)
        sheet.save(out_path, quality=92)


def make_preview_video(video: Path, candidates: list[dict[str, Any]], out_path: Path, cfg: AnalysisConfig) -> None:
    if not candidates:
        return
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        concat = tmp / "concat.txt"
        lines = []
        for cand in candidates:
            clip = tmp / f"candidate_{cand['id']:02d}.mp4"
            vf = f"scale=-2:{cfg.preview_video_height},setsar=1"
            run(
                [
                    "ffmpeg",
                    "-y",
                    "-v",
                    "error",
                    "-ss",
                    f"{cand['start']:.3f}",
                    "-i",
                    str(video),
                    "-t",
                    f"{max(0.1, cand['end'] - cand['start']):.3f}",
                    "-vf",
                    vf,
                    "-c:v",
                    "libx264",
                    "-preset",
                    "veryfast",
                    "-crf",
                    str(cfg.preview_crf),
                    "-c:a",
                    "aac",
                    "-b:a",
                    "128k",
                    "-movflags",
                    "+faststart",
                    str(clip),
                ]
            )
            lines.append(f"file '{clip.as_posix()}'\n")
        concat.write_text("".join(lines), encoding="utf-8")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(concat), "-c", "copy", str(out_path)])


def write_outputs(video: Path, candidates: list[dict[str, Any]], out_dir: Path, cfg: AnalysisConfig) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    video_label = video.as_posix() if not video.is_absolute() else video.name
    payload = {
        "video": video_label,
        "candidate_count": len(candidates),
        "candidates": candidates,
    }
    (out_dir / "highlights.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    sheets_dir = out_dir / "contact_sheets"
    for cand in candidates:
        make_contact_sheet(video, cand, sheets_dir / f"candidate_{cand['id']:02d}.jpg", cfg)
    make_preview_video(video, candidates, out_dir / "preview.mp4", cfg)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", type=Path, help="Input .mov/.MOV/.mp4 video")
    default_config = Path(__file__).resolve().parents[2] / "configs" / "badminton_strict.yaml"
    parser.add_argument("-c", "--config", type=Path, default=default_config)
    parser.add_argument("-o", "--output-dir", type=Path, default=None)
    parser.add_argument("--extra-python-path", default="", help="Extra path used before importing cv2")
    args = parser.parse_args(argv)

    require_binary("ffmpeg")
    require_binary("ffprobe")
    if not args.video.exists():
        raise SystemExit(f"Video not found: {args.video}")

    cfg = load_config(args.config)
    extra_path = args.extra_python_path or cfg.opencv_extra_path or os.environ.get("HIGHLIGHT_OPENCV_PATH", "")
    cv2 = import_cv2(extra_path)
    out_dir = args.output_dir or args.video.with_suffix("").parent / f"{args.video.stem}_highlight_candidates"

    duration = ffprobe_duration(args.video)
    motion = analyze_motion(args.video, cfg, cv2)
    if cfg.audio_weight <= 0 and cfg.min_audio_norm >= 1:
        audio = [(t, 0.0) for t, _ in motion]
    else:
        audio = analyze_audio(args.video, duration, cfg)
    points = combine_points(motion, audio)
    candidates = build_candidates(points, duration, cfg)
    write_outputs(args.video, candidates, out_dir, cfg)

    print(f"Wrote {len(candidates)} candidates to {out_dir / 'highlights.json'}")
    print(f"Contact sheets: {out_dir / 'contact_sheets'}")
    print(f"Preview video: {out_dir / 'preview.mp4'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
