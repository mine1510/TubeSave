import queue
import tempfile
import unittest
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import app
from downloader import DownloadCancelled
from download_diagnostics import LastDownloadLog, MAX_LOG_BYTES, record_network_attempt


class DownloadDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / 'last-download-error.log'

    def report(self, **kwargs):
        return LastDownloadLog({'url': 'https://www.youtube.com/shorts/sK7fTrURiAE'}, path=self.path, **kwargs)

    def test_only_latest_job_error_is_kept_and_next_success_clears_it(self):
        first = self.report()
        with first.capture():
            first.record('previous-stage')
        first.save_error(RuntimeError('previous-error'))
        second = self.report()
        with second.capture():
            self.assertFalse(self.path.exists())
            second.record('latest-stage')
        second.save_error(RuntimeError('latest-error'))
        text = self.path.read_text(encoding='utf-8')
        self.assertIn('latest-error', text)
        self.assertNotIn('previous-error', text)
        self.assertNotIn('previous-stage', text)
        with self.report().capture():
            pass
        self.assertFalse(self.path.exists())
        self.assertEqual(list(self.root.iterdir()), [])

    def test_traceback_versions_and_network_choices_are_recorded_without_credentials(self):
        report = self.report(cookies='Session_id=private-cookie')
        with report.capture():
            record_network_attempt({'format': 'bv+ba', 'cookiefile': 'private-cookie',
                                    'extractor_args': {'youtube': {'player_client': ['visionos'], 'po_token': ['secret-po']}}})
            report.record('Повтор через другой поток…')
            report.output.write("{'Authorization': 'OAuth secret-token', 'Cookie': 'private-cookie'}\n")
            report.output.write('CDN https://user:pass@video.googlevideo.com/videoplayback?sig=signed-secret&token=token-secret\n')
            try:
                raise RuntimeError('HTTP Error 503: private-cookie')
            except RuntimeError as exc:
                report.save_error(exc)
        text = self.path.read_text(encoding='utf-8')
        for secret in ['private-cookie', 'secret-token', 'secret-po', 'signed-secret', 'token-secret', 'user:pass']:
            self.assertNotIn(secret, text)
        for expected in ['yt-dlp', 'Traceback', 'HTTP Error 503', 'visionos', 'bv+ba', 'Повтор через другой поток']:
            self.assertIn(expected, text)

    def test_large_output_is_bounded_and_keeps_last_exception(self):
        report = self.report()
        with report.capture():
            report.output.write('я' * (MAX_LOG_BYTES * 4))
            for i in range(500): report.record(f'event-{i}')
        report.save_error(RuntimeError('last important error'))
        self.assertLessEqual(self.path.stat().st_size, MAX_LOG_BYTES)
        self.assertIn('last important error', self.path.read_text(encoding='utf-8'))
        self.assertLessEqual(len(report.output.getvalue()), MAX_LOG_BYTES)

    def test_unwritable_log_does_not_replace_download_error(self):
        report = self.report()
        with patch.object(Path, 'write_bytes', side_effect=PermissionError):
            self.assertIsNone(report.save_error(RuntimeError('original download failure')))

    def run_job(self, effect):
        ui = MagicMock()
        ui._events = queue.Queue()
        ui._cancel_event = Event()
        ui._pending_jobs.return_value = []
        job = app.QueueJob(1, 'https://www.youtube.com/shorts/sK7fTrURiAE', False, 'best', 'aac', self.root)
        factory = lambda metadata, **kwargs: LastDownloadLog(metadata, path=self.path, **kwargs)
        with patch.object(app, 'LastDownloadLog', side_effect=factory), \
             patch.object(app, 'run_download', side_effect=effect), \
             patch.object(app.threading, 'Thread', side_effect=lambda target, **kwargs: SimpleNamespace(start=target)):
            app.YouTubeDownloaderApp._run_queue_job(ui, job)
        return list(ui._events.queue)

    def test_app_failure_creates_report_and_shows_its_path(self):
        def fail(*args, **kwargs):
            kwargs['status_callback']('Повтор через другой поток…')
            raise RuntimeError('HTTP Error 503: Service Unavailable')
        events = self.run_job(fail)
        self.assertTrue(self.path.exists())
        self.assertIn('Повтор через другой поток', self.path.read_text(encoding='utf-8'))
        done = [value for event, value in events if event == 'done'][-1]
        self.assertFalse(done[0])
        self.assertIn(str(self.path), done[1])

    def test_app_success_or_cancellation_leaves_no_stale_error(self):
        source = self.root / 'video.mp4'
        source.write_bytes(b'fixture')
        for effect in [lambda *args, **kwargs: source, DownloadCancelled('cancelled')]:
            with self.subTest(effect=effect):
                self.path.write_text('stale error', encoding='utf-8')
                self.run_job(effect)
                self.assertFalse(self.path.exists())


if __name__ == '__main__':
    unittest.main()
