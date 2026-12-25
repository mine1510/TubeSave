import unittest
from unittest.mock import MagicMock, patch
import app


class BrowserHandoffTests(unittest.TestCase):
    def test_yandex_handoff_preserves_session_and_forces_audio(self):
        ui = MagicMock()
        ui._last_external = None
        ui._quality = "best"
        ui._audio_format = "aac"
        ui._is_downloading = False
        ui._pending_jobs.return_value = []
        with patch.object(app, "notify_windows"):
            app.YouTubeDownloaderApp.receive_external_url(
                ui, "https://music.yandex.ru/track/2", auto_start=True,
                cookies="Session_id=fake-session; irrelevant=discard")
        self.assertTrue(ui._enqueue_urls.call_args.kwargs["audio_only"])
        self.assertEqual(ui._enqueue_urls.call_args.kwargs["cookies"], "Session_id=fake-session")

    def test_launch_without_autostart_does_not_suppress_authenticated_download(self):
        ui = MagicMock()
        ui._last_external = None
        ui._quality = "best"
        ui._audio_format = "aac"
        ui._is_downloading = False
        ui._pending_jobs.return_value = []
        url = "https://www.youtube.com/watch?v=j76GS_r7pNk"
        with patch.object(app, "notify_windows"):
            app.YouTubeDownloaderApp.receive_external_url(ui, url, auto_start=False)
            ui._enqueue_urls.assert_not_called()
            app.YouTubeDownloaderApp.receive_external_url(ui, url, auto_start=True, cookies="session-payload")
        ui._enqueue_urls.assert_called_once()
        self.assertEqual(ui._enqueue_urls.call_args.kwargs["cookies"], "session-payload")
        self.assertEqual(ui._pending_cookies, "")


if __name__ == "__main__":
    unittest.main()
