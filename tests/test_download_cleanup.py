"""Failed jobs clean their media files without deleting unrelated downloads."""
import contextlib
import tempfile
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch

import downloader as d


URL = "https://www.youtube.com/watch?v=BaW_jenozKc"


class DownloadCleanupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.output = self.root / "output"
        self.output.mkdir()
        self.temp = self.root / "temp"
        self.temp.mkdir()
        self.existing = self.output / "saved.mp4"
        self.existing.write_bytes(b"saved video")
        self.unrelated = self.temp / "other-download.part"
        self.unrelated.write_bytes(b"other job")

    def test_purge_preserves_existing_and_external_tracked_files(self):
        cleanup = d.DownloadCleanup(self.output)
        cleanup.track(self.existing)
        cleanup.track(self.unrelated)
        partial = self.output / "new.mp4.part"
        partial.write_bytes(b"partial")
        cleanup.track(partial)
        job = cleanup.temp_directory(self.temp)
        (job / "fragments").mkdir()
        (job / "fragments" / "1.part").write_bytes(b"fragment")
        cleanup.purge()
        self.assertEqual(list(self.output.iterdir()), [self.existing])
        self.assertEqual(self.existing.read_bytes(), b"saved video")
        self.assertEqual(list(self.temp.iterdir()), [self.unrelated])

    def run_download(self, effect, **overrides):
        with contextlib.ExitStack() as stack:
            stack.enter_context(patch.object(d, "_ydl_storage_opts", return_value={
                "paths": {"temp": str(self.temp)}, "cachedir": False,
            }))
            stack.enter_context(patch.object(d, "_ydl_js_runtimes", return_value={}))
            stack.enter_context(patch.object(d, "get_impersonate_target", return_value=None))
            stack.enter_context(patch.object(d, "_ensure_youtube_cookiefile", return_value=None))
            stack.enter_context(patch.object(d, "_try_download", side_effect=effect))
            stack.enter_context(patch.object(d, "ensure_premiere_compatible",
                                            side_effect=lambda path, *args: path))
            for name, value in overrides.items():
                stack.enter_context(patch.object(d, name, side_effect=value))
            return d.download_video(URL, self.output)

    def files_from_attempt(self, url, opts, *args, **kwargs):
        job = Path(opts["paths"]["temp"])
        (job / "video.f137.mp4.part").write_bytes(b"partial video")
        (job / "video.f140.m4a").write_bytes(b"audio")
        (job / "video.ytdl").write_bytes(b"resume state")
        (job / "video.jpg").write_bytes(b"thumbnail")
        (self.output / "video.mp4.part").write_bytes(b"partial output")

    def assert_clean(self):
        self.assertEqual(list(self.output.iterdir()), [self.existing])
        self.assertEqual(list(self.temp.iterdir()), [self.unrelated])

    def test_download_error_cleans_temp_and_output(self):
        error = d.yt_dlp.utils.DownloadError("fatal test error")

        def attempt(*args, **kwargs):
            self.files_from_attempt(*args, **kwargs)
            raise error

        with self.assertRaises(d.yt_dlp.utils.DownloadError) as caught:
            self.run_download(attempt)
        self.assertIs(caught.exception, error)
        self.assert_clean()

    def test_postprocessing_error_also_cleans_completed_download(self):
        def attempt(*args, **kwargs):
            self.files_from_attempt(*args, **kwargs)
            final = self.output / "video.mp4"
            final.write_bytes(b"downloaded video")
            return final, {}

        with self.assertRaisesRegex(RuntimeError, "conversion failed"):
            self.run_download(attempt, ensure_premiere_compatible=RuntimeError("conversion failed"))
        self.assert_clean()

    def test_success_keeps_result_and_removes_temp_workspace(self):
        def attempt(url, opts, *args, **kwargs):
            (Path(opts["paths"]["temp"]) / "leftover.ytdl").write_text("resume")
            final = self.output / "video.mp4"
            final.write_bytes(b"complete video")
            return final, {}

        result = self.run_download(attempt)
        self.assertEqual(result.read_bytes(), b"complete video")
        self.assertTrue(self.existing.exists())
        self.assertEqual(list(self.temp.iterdir()), [self.unrelated])

    def test_cancellation_does_not_delete_tracked_existing_video(self):
        cleanup = d.DownloadCleanup(self.output)
        cancelled = Event()
        cancelled.set()
        with self.assertRaises(d.DownloadCancelled):
            d._abort_if_cancelled({"filename": str(self.existing)}, cancelled, cleanup)
        cleanup.purge()
        self.assertEqual(self.existing.read_bytes(), b"saved video")

    def test_yandex_trim_error_removes_new_download(self):
        def download(*args, **kwargs):
            result = self.output / "track.m4a"
            result.write_bytes(b"audio")
            return result

        with patch.object(d, "download_yandex_music", side_effect=download), \
             patch.object(d, "trim_existing_file", side_effect=RuntimeError("trim failed")):
            with self.assertRaisesRegex(RuntimeError, "trim failed"):
                d.download_video("https://music.yandex.ru/track/123", self.output, start_time=1)
        self.assert_clean()


if __name__ == "__main__":
    unittest.main()
