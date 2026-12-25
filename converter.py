"""Convert a local video to an MP4 using TubeSave's bundled FFmpeg."""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
from collections.abc import Callable, Iterator
from pathlib import Path
from threading import Event
from typing import BinaryIO

from downloader import get_ffmpeg_location


PAD_TO_EVEN_SIZE = "pad=ceil(iw/2)*2:ceil(ih/2)*2"
HDR_TRANSFERS = {"smpte2084", "arib-std-b67"}


class ConversionCancelled(Exception):
    pass


def _complete_lines(stream: BinaryIO) -> Iterator[bytes]:
    # FFmpeg may still be writing the last line. Read that line again on the next poll.
    while True:
        position = stream.tell()
        line = stream.readline()
        if not line.endswith(b"\n"):
            stream.seek(position)
            return
        yield line


def _read_duration(log: BinaryIO) -> float | None:
    for line in _complete_lines(log):
        if line.lstrip().startswith(b"Duration: N/A"):
            return 0.0
        match = re.match(rb"^\s+Duration: (\d+):(\d{2}):(\d{2}(?:\.\d+)?),", line)
        if match:
            hours, minutes, seconds = match.groups()
            return int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    return None


def _read_progress(updates: BinaryIO, duration: float) -> int:
    elapsed_us = 0
    for line in _complete_lines(updates):
        key, _, value = line.strip().partition(b"=")
        if key == b"out_time_us" and value.isdigit():
            elapsed_us = max(elapsed_us, int(value))
    # FFmpeg still needs to finish the MP4 and the app needs to publish the file.
    elapsed_seconds = elapsed_us / 1_000_000
    return min(99, int(elapsed_seconds / duration * 100))


def _run_ffmpeg(
    command: list[str],
    log: BinaryIO,
    cancel_event: Event,
    *,
    stdout: BinaryIO | int = subprocess.DEVNULL,
    poll_progress: Callable[[], None] | None = None,
) -> int:
    if cancel_event.is_set():
        raise ConversionCancelled
    with subprocess.Popen(
        command, stdin=subprocess.DEVNULL, stdout=stdout, stderr=log,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ) as process:
        try:
            while process.poll() is None:
                if cancel_event.wait(0.1):
                    raise ConversionCancelled
                if poll_progress is not None:
                    poll_progress()
        finally:
            if process.poll() is None:
                process.kill()
    if cancel_event.is_set():
        raise ConversionCancelled
    return process.returncode


def _ffmpeg_error(log: BinaryIO, fallback: str) -> RuntimeError:
    log.seek(0, os.SEEK_END)
    log.seek(max(0, log.tell() - 2048))
    details = log.read().decode("utf-8", errors="replace").strip()
    return RuntimeError(details or fallback)


def _mp4_color_options(input_command: list[str], cancel_event: Event) -> list[str]:
    # Inspect the decoded frame of the same stream we will encode. MOV container
    # metadata alone can disagree with the color properties of that frame.
    with tempfile.TemporaryFile() as log:
        status = _run_ffmpeg(
            [*input_command, "-map", "0:V:0", "-vf", "showinfo=checksum=0",
             "-frames:v", "1", "-f", "null", "-"],
            log, cancel_event,
        )
        if status != 0:
            raise _ffmpeg_error(log, "Не удалось прочитать исходное видео.")
        log.seek(0)
        frame = log.read().decode("utf-8", errors="replace")

    tags = re.search(
        r"^\[Parsed_showinfo_[^\r\n]*?\]\s*color_range:\S+ "
        r"color_space:([\w-]+) color_primaries:([\w-]+) color_trc:([\w-]+)",
        frame,
        re.MULTILINE,
    )
    matrix, primaries, transfer = tags.groups() if tags else ("", "", "")
    color_tags = []
    if transfer in HDR_TRANSFERS:
        # Tone map in linear light before the final quantization to SDR H.264.
        # Normalize to the HDR reference white of 203 cd/m².
        fallback_tags = []
        if matrix == "unknown":
            fallback_tags.append("colorspace=bt2020nc")
        if primaries == "unknown":
            fallback_tags.append("color_primaries=bt2020")
        filters = [
            "zscale=transfer=linear:npl=203", "format=gbrpf32le",
            "zscale=primaries=709", "tonemap=mobius",
            "zscale=transfer=709:matrix=709:range=limited:dither=error_diffusion",
        ]
        if fallback_tags:
            filters.insert(0, "setparams=" + ":".join(fallback_tags))
        color_tags = ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709"]
    else:
        # Rescale full-range samples to the encoded range instead of changing
        # their label. Keep the matrix, primaries and transfer of SDR YUV input.
        scale = "scale=in_range=auto:out_range=tv"
        if matrix == "gbr":
            scale += ":out_color_matrix=bt709"
            color_tags = ["-colorspace", "bt709"]
        filters = [scale]
    vf = ",".join([PAD_TO_EVEN_SIZE, *filters, "format=yuv420p"])
    return ["-vf", vf, "-pix_fmt", "yuv420p", "-color_range", "tv", *color_tags]


def convert_to_mp4(
    source: Path,
    destination: Path,
    cancel_event: Event,
    *,
    progress_callback: Callable[[int], None] | None = None,
) -> None:
    if not source.is_file():
        raise ValueError("Исходный видеофайл не найден.")
    if destination.suffix.lower() != ".mp4":
        raise ValueError("Выберите имя выходного файла с расширением .mp4.")
    if os.path.lexists(destination):
        raise ValueError("Файл с таким именем уже существует. Выберите другое имя.")
    if not destination.parent.is_dir():
        raise ValueError("Папка для сохранения не найдена.")
    if cancel_event.is_set():
        raise ConversionCancelled

    with tempfile.TemporaryDirectory(prefix=".tubesave-", dir=destination.parent) as temp_dir:
        workspace = Path(temp_dir).absolute()
        output = workspace / "video.mp4"
        log_path = workspace / "ffmpeg.log"
        progress_path = workspace / "progress.log"
        input_command = [
            get_ffmpeg_location(),
            "-hide_banner", "-loglevel", "info", "-nostdin", "-nostats",
            "-protocol_whitelist", "file", "-i", str(source.absolute()),
        ]
        command = [
            *input_command,
            "-progress", "pipe:1", "-stats_period", "0.25",
            "-map", "0:V:0", "-map", "0:a?",
            *_mp4_color_options(input_command, cancel_event),
            "-c:v", "libx264", "-crf", "18",
            "-fps_mode", "passthrough",
            "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart+write_colr",
            str(output),
        ]
        with (
            log_path.open("wb") as log_writer,
            log_path.open("rb") as log,
            progress_path.open("wb") as progress_writer,
            progress_path.open("rb") as updates,
        ):
            duration = None
            last_percent = -1

            def report_progress() -> None:
                nonlocal duration, last_percent
                if progress_callback is None:
                    return
                if duration is None:
                    duration = _read_duration(log)
                if duration:
                    percent = _read_progress(updates, duration)
                    if percent > last_percent:
                        last_percent = percent
                        progress_callback(percent)

            status = _run_ffmpeg(
                command, log_writer, cancel_event,
                stdout=progress_writer, poll_progress=report_progress,
            )
            if status != 0 or not output.is_file() or output.stat().st_size == 0:
                raise _ffmpeg_error(log, "FFmpeg не смог создать видеофайл.")

        # Publish only a complete file, and refuse to replace a file created meanwhile.
        try:
            if os.name == "nt":
                output.rename(destination)
            else:
                os.link(output, destination)
        except FileExistsError as exc:
            raise ValueError("Файл с таким именем уже существует. Выберите другое имя.") from exc
