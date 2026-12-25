"""One bounded, redacted error report for the latest queue download."""
from __future__ import annotations

import contextlib
import contextvars
import io
import json
import platform
import re
import sys
import traceback
from collections import deque
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

MAX_LOG_BYTES = 128 * 1024
_active = contextvars.ContextVar("tubesave_download_diagnostics", default=None)


class TailBuffer(io.StringIO):
    def write(self, text: str) -> int:
        count = len(text)
        super().write(text)
        if self.tell() > MAX_LOG_BYTES:
            tail = self.getvalue()[-MAX_LOG_BYTES:]
            self.seek(0)
            self.truncate()
            super().write(tail)
        return count


class LastDownloadLog:
    def __init__(self, metadata: dict, *, cookies: str = "", path: Path | None = None):
        if path is None:
            from bridge import user_data_dir
            path = user_data_dir() / "last-download-error.log"
        self.path = path
        self.metadata = metadata
        self.started = datetime.now().astimezone().isoformat(timespec="seconds")
        self.events = deque(maxlen=200)
        self.output = TailBuffer()
        self.secrets = []
        try:
            items = json.loads(cookies)
            if isinstance(items, list):
                self.secrets = [str(item.get("value") or "") for item in items if isinstance(item, dict)]
        except (ValueError, TypeError):
            self.secrets = [part.split("=", 1)[1].strip() for part in cookies.split(";") if "=" in part]
        self.secrets = sorted((s for s in self.secrets if len(s) >= 4), key=len, reverse=True)

    def redact(self, text: str) -> str:
        for secret in self.secrets:
            text = text.replace(secret, "[REDACTED]")
        text = re.sub(r"(?im)(['\"]?\b(?:cookie|cookies|authorization|ya-client-cookie|access_token|refresh_token|client_secret|Session_id|sessionid2)['\"]?\s*[:=]\s*).*$",
                      r"\1[REDACTED]", text)
        text = re.sub(r"(?i)\b(?:Bearer|OAuth)\s+[^\s,}\"']+", "[REDACTED AUTH]", text)

        def safe_url(match):
            raw = match.group(0)
            try:
                parsed = urlsplit(raw)
                return urlunsplit((parsed.scheme, parsed.hostname or "", parsed.path,
                                   "[REDACTED]" if parsed.query else "", ""))
            except ValueError:
                return "[REDACTED URL]"
        return re.sub(r"https?://[^\s<>\"']+", safe_url, text)

    def record(self, message: str) -> None:
        self.events.append(f"[{datetime.now().astimezone().isoformat(timespec='seconds')}] {self.redact(message)}")

    @contextlib.contextmanager
    def capture(self):
        # A successful or cancelled new job must not leave an older job's error.
        with contextlib.suppress(OSError):
            self.path.unlink(missing_ok=True)
        token = _active.set(self)
        try:
            yield self
        finally:
            _active.reset(token)

    def save_error(self, error: Exception) -> Path | None:
        from version import APP_VERSION, EXTENSION_VERSION
        from yt_dlp.version import __version__ as ytdlp_version
        header = (f"TubeSave {APP_VERSION} / extension {EXTENSION_VERSION} / yt-dlp {ytdlp_version}\n"
                  f"Started: {self.started}\nPython: {sys.version.split()[0]} / {platform.system()} {platform.release()}\n"
                  f"Download: {json.dumps(self.metadata, ensure_ascii=False)}\n\n")
        detail = ("Stages and attempts:\n" + "\n".join(self.events) +
                  "\n\nDownloader output:\n" + self.output.getvalue() +
                  "\n\nException:\n" + "".join(traceback.format_exception(type(error), error, error.__traceback__)))
        header_bytes = self.redact(header).encode("utf-8")[:8192].decode("utf-8", errors="ignore").encode("utf-8")
        tail = self.redact(detail).encode("utf-8")[-(MAX_LOG_BYTES - len(header_bytes)):]
        data = header_bytes + tail.decode("utf-8", errors="ignore").encode("utf-8")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_bytes(data)
        except OSError:
            return None
        return self.path


def record_network_attempt(opts: dict) -> None:
    report = _active.get()
    if report is None:
        return
    youtube = (opts.get("extractor_args") or {}).get("youtube") or {}
    report.record("Network attempt: " + json.dumps({
        "clients": youtube.get("player_client"), "format": opts.get("format"),
        "transport": "curl impersonation" if opts.get("impersonate") else "native HTTP",
        "chunk_bytes": opts.get("http_chunk_size"), "authenticated": bool(opts.get("cookiefile")),
        "retries": opts.get("retries"), "fragment_retries": opts.get("fragment_retries"),
    }, ensure_ascii=False))
