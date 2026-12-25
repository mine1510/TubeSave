"""Cancellation interrupts blocked work and preserves other queued downloads."""
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

import app
from downloader import DownloadCancelled
import download_worker as worker


FAKE_WORKER = '''
import json, pathlib, subprocess, sys, time
request = json.loads(pathlib.Path(sys.argv[-2]).read_text(encoding='utf-8'))
sys.stdout = open(sys.argv[-1], 'a', encoding='utf-8', buffering=1)
root = pathlib.Path(request['workspace']) / 'media'
root.mkdir()
result = root / 'video.mp4'
result.write_bytes(b'new video')
if request['url'] == 'blocked':
    child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
    print(json.dumps(['status', 'child:' + str(child.pid)]), flush=True)
    print(json.dumps(['status', 'ready']), flush=True)
    time.sleep(60)
elif request['url'] == 'error':
    print(json.dumps(['error', 'download failed']), flush=True)
else:
    print(json.dumps(['progress', {'status': 'downloading', 'downloaded_bytes': 9}]), flush=True)
    print(json.dumps(['result', str(result)]), flush=True)
'''


class WorkerCancellationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.existing = self.folder / 'video.mp4'
        self.existing.write_bytes(b'existing video')
        popen = subprocess.Popen

        def start(command, **kwargs):
            if '--download-worker' not in command:
                return popen(command, **kwargs)
            return popen([sys.executable, '-u', '-c', FAKE_WORKER, *command[-2:]], **kwargs)

        self.patcher = patch.object(worker.subprocess, 'Popen', side_effect=start)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def test_blocked_download_cancels_then_next_job_succeeds(self):
        cancelled = threading.Event()
        started = []

        def status(message):
            started.append(message)
            if message == 'ready':
                cancelled.set()

        start = time.monotonic()
        with self.assertRaises(DownloadCancelled):
            worker.run_download('blocked', self.folder, status_callback=status,
                                cancel_event=cancelled)
        self.assertLess(time.monotonic() - start, 5)
        self.assertEqual(started[-1], 'ready')
        self.assertTrue(started[0].startswith('child:'))
        if sys.platform == 'win32':
            import ctypes
            kernel = ctypes.windll.kernel32
            kernel.OpenProcess.restype = ctypes.c_void_p
            kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
            kernel.CloseHandle.argtypes = [ctypes.c_void_p]
            handle = kernel.OpenProcess(0x00100000, False, int(started[0].split(':')[1]))
            if handle:
                try:
                    self.assertEqual(kernel.WaitForSingleObject(handle, 0), 0,
                                     'Child conversion process is still running')
                finally:
                    kernel.CloseHandle(handle)
        self.assertEqual(list(self.folder.iterdir()), [self.existing])
        progress = []
        result = worker.run_download('success', self.folder, progress_hook=progress.append)
        self.assertEqual(result.read_bytes(), b'new video')
        self.assertEqual(self.existing.read_bytes(), b'existing video')
        self.assertEqual(result.name, 'video (1).mp4')
        self.assertEqual(progress[0]['downloaded_bytes'], 9)
        self.assertFalse(list(self.folder.glob('.tubesave-*')))

    def test_error_cleans_workspace(self):
        with self.assertRaisesRegex(worker.DownloadWorkerError, 'download failed'):
            worker.run_download('error', self.folder)
        self.assertEqual(list(self.folder.iterdir()), [self.existing])

    def test_pre_cancelled_job_never_launches(self):
        cancelled = threading.Event()
        cancelled.set()
        with self.assertRaises(DownloadCancelled):
            worker.run_download('blocked', self.folder, cancel_event=cancelled)
        worker.subprocess.Popen.assert_not_called()


class QueueCancellationTests(unittest.TestCase):
    def job(self, number, status):
        return app.QueueJob(number, f'https://youtu.be/video{number}', False,
                            'best', 'aac', Path('.'), status=status)

    def test_cancel_pending_leaves_active_and_other_pending(self):
        ui = MagicMock()
        active, pending, following = (self.job(1, 'running'), self.job(2, 'pending'),
                                      self.job(3, 'pending'))
        ui._queue_jobs = [active, pending, following]
        ui._active_job = active
        app.YouTubeDownloaderApp._remove_queue_job(ui, pending.id)
        self.assertEqual([job.status for job in ui._queue_jobs],
                         ['running', 'cancelled', 'pending'])
        ui._cancel_download.assert_not_called()

    def test_cancel_active_uses_same_cancellation(self):
        ui = MagicMock()
        active = self.job(1, 'running')
        ui._queue_jobs = [active]
        ui._active_job = active
        app.YouTubeDownloaderApp._remove_queue_job(ui, active.id)
        ui._cancel_download.assert_called_once()

    def test_clearing_history_preserves_cancelling_job(self):
        ui = MagicMock()
        active = self.job(1, 'cancelling')
        ui._queue_jobs = [active, self.job(2, 'done'), self.job(3, 'pending')]
        app.YouTubeDownloaderApp._clear_finished_jobs(ui)
        self.assertEqual([job.status for job in ui._queue_jobs], ['cancelling', 'pending'])


if __name__ == '__main__':
    unittest.main()
