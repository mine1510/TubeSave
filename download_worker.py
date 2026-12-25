"""Run downloads in a disposable process so blocked network calls are cancellable."""
from __future__ import annotations

import contextlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time


class DownloadWorkerError(RuntimeError):
    """The child already wrote its detailed, redacted error report."""


def _stop_process(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    if os.name == "nt":
        # yt-dlp may be waiting for ffmpeg or a JavaScript runtime.
        try:
            subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW, timeout=3,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass
    else:
        import signal
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
    if process.poll() is None:
        process.kill()
    process.wait()


def run_download(url, output_dir, progress_hook=None, status_callback=None, *,
                 cancel_event=None, **options) -> Path:
    from downloader import DownloadCancelled

    def check_cancel():
        if cancel_event is not None and cancel_event.is_set():
            raise DownloadCancelled("Загрузка отменена")

    check_cancel()
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    # The parent owns all intermediate files, even after forcibly stopping a child.
    with tempfile.TemporaryDirectory(prefix=".tubesave-", dir=output_dir) as workspace:
        command = ([sys.executable, "--download-worker"] if getattr(sys, "frozen", False)
                   else [sys.executable, "-u", str(Path(__file__).resolve()), "--download-worker"])
        request_path = Path(workspace) / "request.json"
        events_path = Path(workspace) / "events.jsonl"
        request_path.write_text(json.dumps({"url": url, "workspace": workspace, "options": options}), encoding="utf-8")
        events_path.touch()
        process = subprocess.Popen(
            command + [str(request_path), str(events_path)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            start_new_session=os.name != "nt",
        )
        result = None
        try:
            with events_path.open(encoding="utf-8") as messages:
                while True:
                    check_cancel()
                    position = messages.tell()
                    line = messages.readline()
                    if not line.endswith("\n"):
                        messages.seek(position)
                        if process.poll() is not None:
                            # Re-read once after exit to include the last flushed result.
                            line = messages.readline()
                            if not line.endswith("\n"):
                                break
                        else:
                            time.sleep(0.05)
                            continue
                    event, payload = json.loads(line)
                    if event == "progress" and progress_hook:
                        progress_hook(payload)
                    elif event == "status" and status_callback:
                        status_callback(payload)
                    elif event == "result":
                        result = Path(payload)
                    elif event == "error":
                        raise DownloadWorkerError(payload)
            check_cancel()
            if process.wait() != 0 or result is None:
                raise RuntimeError("Процесс загрузки завершился без результата")
            media_dir = Path(workspace) / "media"
            if not result.is_file() or result.resolve().parent != media_dir.resolve():
                raise RuntimeError("Процесс загрузки вернул неверный путь к файлу")
            destination = output_dir / result.name
            index = 1
            while destination.exists():
                destination = output_dir / f"{result.stem} ({index}){result.suffix}"
                index += 1
            shutil.move(str(result), str(destination))
            return destination
        finally:
            _stop_process(process)


def worker_main(request_path=None, events_path=None) -> None:
    if request_path is None:
        request_path, events_path = sys.argv[-2:]
    with open(events_path, "a", encoding="utf-8", buffering=1) as protocol:
        _worker_main(request_path, protocol)


def _worker_main(request_path, protocol) -> None:
    # Keep the protocol stream separate from yt-dlp and third-party console output.

    def send(event, payload):
        protocol.write(json.dumps((event, payload), ensure_ascii=True, default=str) + "\n")
        protocol.flush()

    request = json.loads(Path(request_path).read_text(encoding="utf-8"))
    from download_diagnostics import LastDownloadLog
    diagnostics = LastDownloadLog({"url": request["url"], **request["options"]},
                                  cookies=request["options"].get("cookies", ""))
    # Cookies are secrets, not diagnostic metadata.
    diagnostics.metadata.pop("cookies", None)
    try:
        with diagnostics.capture(), contextlib.redirect_stdout(diagnostics.output), \
                contextlib.redirect_stderr(diagnostics.output):
            import downloader
            storage_opts = downloader._ydl_storage_opts

            def isolated_storage():
                opts = storage_opts()
                opts["paths"]["temp"] = str(Path(request["workspace"]) / "temp")
                return opts

            downloader._ydl_storage_opts = isolated_storage

            def status(message):
                diagnostics.record(message)
                send("status", message)

            def progress(data):
                keys = ("status", "filename", "total_bytes", "total_bytes_estimate",
                        "downloaded_bytes", "speed", "eta", "_speed_str", "_eta_str")
                send("progress", {key: data[key] for key in keys if key in data})

            result = downloader.download_video(
                request["url"], Path(request["workspace"]) / "media",
                progress_hook=progress, status_callback=status, **request["options"],
            )
        send("result", str(result))
    except Exception as exc:
        log_path = diagnostics.save_error(exc)
        message = diagnostics.redact(str(exc))
        if log_path:
            message += f"\n\nЛог последней загрузки: {log_path}"
        send("error", message)


if __name__ == "__main__":
    worker_main()
