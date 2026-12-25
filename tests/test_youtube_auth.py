"""Authentication retries use fake sessions; never access real browser cookies."""
import contextlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import downloader as d
from yt_dlp.utils import DownloadError


AGE_ERROR = "This video is age-restricted. Sign in to confirm your age"
URL = "https://www.youtube.com/watch?v=BaW_jenozKc"


class YouTubeAuthenticationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / "video.mp4"
        self.source.write_bytes(b"fake video")
        self.cookiefile = self.root / "fake-cookies.txt"

    def download_context(self, errors, sessions):
        stack = contextlib.ExitStack()
        stack.enter_context(patch.object(d, "build_ydl_opts", return_value={}))
        stack.enter_context(patch.object(d, "_ensure_youtube_cookiefile", side_effect=sessions))
        stack.enter_context(patch.object(d, "ensure_premiere_compatible", return_value=self.source))
        stack.enter_context(patch.object(d, "_youtube_saved_session_alternative", return_value=None))
        stack.enter_context(patch.object(d, "_remember_youtube_session"))
        attempt = stack.enter_context(patch.object(d, "_try_download", side_effect=errors))
        return stack, attempt

    def test_age_messages_trigger_auth_not_bot_error(self):
        for text in [AGE_ERROR, "Please verify your age", "Age verification required",
                     "This video may be inappropriate for some users"]:
            with self.subTest(text=text):
                self.assertTrue(d._youtube_needs_client_fallback(text))
                self.assertTrue(d._youtube_needs_cookies(text))
                self.assertFalse(d._is_youtube_bot_check(text))

    def test_empty_or_missing_fragment_retries_direct_stream(self):
        for message in ["The downloaded file is empty",
                        "fragment 3 not found, unable to continue"]:
            with self.subTest(message=message):
                stack, attempt = self.download_context(
                    [DownloadError(message), (self.source, {})], [None])
                with stack:
                    self.assertEqual(d.download_video(URL, self.root), self.source)
                self.assertEqual(attempt.call_count, 2)
                self.assertTrue(attempt.call_args_list[1].args[1]["format"].startswith(
                    "bv*[protocol=https]+ba[protocol=https]/"))

    def test_fallback_selects_direct_streams_at_original_resolution(self):
        formats = [
            {"format_id": "137", "url": "https://example.invalid/video", "ext": "mp4",
             "protocol": "https", "width": 1080, "height": 1920,
             "vcodec": "avc1", "acodec": "none"},
            {"format_id": "616", "url": "https://example.invalid/hls", "ext": "mp4",
             "protocol": "m3u8_native", "width": 1080, "height": 1920,
             "vcodec": "vp9", "acodec": "none"},
            {"format_id": "140", "url": "https://example.invalid/audio", "ext": "m4a",
             "protocol": "https", "vcodec": "none", "acodec": "mp4a.40.2"},
        ]
        with d.yt_dlp.YoutubeDL({"quiet": True}) as ydl:
            selector = ydl.build_format_selector(d.fallback_format_selector(url=URL))
            selected = list(selector({"formats": formats, "incomplete_formats": False}))
        self.assertEqual([f["format_id"] for f in selected[0]["requested_formats"]],
                         ["137", "140"])

    def test_youtube_does_not_skip_missing_fragments(self):
        with patch.object(d, "_ydl_storage_opts", return_value={}), \
             patch.object(d, "_ydl_js_runtimes", return_value={}):
            for audio_only in [False, True]:
                opts = d.build_ydl_opts(self.root, site="youtube", url=URL,
                                        audio_only=audio_only, impersonate=False)
                self.assertFalse(opts["skip_unavailable_fragments"])

    def test_curl_reset_retries_native_transport_and_keeps_account(self):
        clients = [MagicMock(), MagicMock()]
        clients[0].extract_info.side_effect = DownloadError(
            "Failed to perform, curl: (56) Connection closed abruptly")
        clients[1].extract_info.return_value = {"id": "fixture"}
        used = []

        @contextlib.contextmanager
        def ydl(opts):
            used.append(dict(opts))
            yield clients[len(used) - 1]

        opts = {"impersonate": "chrome", "cookiefile": str(self.cookiefile),
                "extractor_args": {"youtube": {"player_client": ["web"]}}}
        with patch.object(d, "_youtube_dl", side_effect=ydl), \
             patch.object(d, "_resolve_output_path", return_value=self.source):
            self.assertEqual(d._try_download(URL, opts)[0], self.source)
        self.assertNotIn("impersonate", used[1])
        self.assertEqual(used[1]["http_chunk_size"], 1024 * 1024)
        self.assertEqual(used[1]["cookiefile"], str(self.cookiefile))
        self.assertEqual(used[1]["extractor_args"], opts["extractor_args"])
        self.assertIn("impersonate", opts)

    def test_network_errors_reach_fallback_without_requesting_account(self):
        for message in ["curl: (56) Connection closed abruptly", "Connection reset by peer",
                        "curl: (92) HTTP/2 stream was not closed cleanly"]:
            with self.subTest(message=message):
                self.assertTrue(d._youtube_needs_client_fallback(message))
                self.assertFalse(d._youtube_needs_cookies(message))
                stack, attempt = self.download_context(
                    [DownloadError(message), (self.source, {})], [None])
                with stack:
                    d.download_video(URL, self.root)
                retry = attempt.call_args_list[1].args[1]
                self.assertNotIn("impersonate", retry)
                self.assertEqual(retry["http_chunk_size"], 1024 * 1024)

    def test_server_errors_retry_direct_https_without_requesting_cookies(self):
        for code in [500, 502, 503, 504]:
            message = f"[download] Got error: HTTP Error {code}: Service Unavailable. Giving up after 3 retries"
            with self.subTest(code=code):
                stack, attempt = self.download_context(
                    [DownloadError(message), (self.source, {})], [None])
                with stack:
                    self.assertEqual(d.download_video(URL, self.root), self.source)
                self.assertEqual(attempt.call_count, 2)
                retry = attempt.call_args_list[1].args[1]
                self.assertTrue(retry["format"].startswith("bv*[protocol=https]+ba[protocol=https]/"))
                self.assertNotIn("impersonate", retry)
                self.assertNotIn("cookiefile", retry)
                self.assertEqual(retry["http_chunk_size"], 1024 * 1024)

    def test_failed_server_error_fallback_reports_its_current_error(self):
        stack, attempt = self.download_context(
            [DownloadError("HTTP Error 503: Service Unavailable"),
             DownloadError("HTTP Error 502: Bad Gateway")], [None])
        with stack, self.assertRaisesRegex(DownloadError, "502"):
            d.download_video(URL, self.root)
        self.assertEqual(attempt.call_count, 2)

    def test_server_error_retry_retains_required_account(self):
        stack, attempt = self.download_context(
            [DownloadError(AGE_ERROR), DownloadError("HTTP Error 503: Service Unavailable"),
             (self.source, {})], [self.cookiefile])
        with stack, patch.object(d, "_cookie_file_has_youtube_auth", return_value=True):
            self.assertEqual(d.download_video(URL, self.root), self.source)
        self.assertEqual(attempt.call_count, 3)
        self.assertEqual(attempt.call_args_list[-1].args[1]["cookiefile"], str(self.cookiefile))

    def test_unavailable_video_retry_uses_embedded_player(self):
        stack, attempt = self.download_context(
            [DownloadError('This video is not available'), (self.source, {})], [None])
        with stack:
            self.assertEqual(d.download_video(URL, self.root), self.source)
        retry = attempt.call_args_list[-1].args[1]
        self.assertEqual(retry['extractor_args']['youtube']['player_client'], ['web_embedded'])
        self.assertNotIn('cookiefile', retry)

    def test_runtime_enables_full_default_clients(self):
        from yt_dlp.extractor.youtube._video import YoutubeIE
        opts = {"js_runtimes": {"node": {"path": "fixture-node.exe"}}}
        result = d._with_youtube_preferred_clients(opts)
        self.assertEqual(result["extractor_args"]["youtube"]["player_client"],
                         list(YoutubeIE._DEFAULT_CLIENTS))
        self.assertEqual(result["js_runtimes"], opts["js_runtimes"])
        self.assertNotIn("extractor_args", opts)

    def test_no_runtime_uses_jsless_clients(self):
        from yt_dlp.extractor.youtube._video import YoutubeIE
        result = d._with_youtube_preferred_clients({})
        self.assertEqual(result["extractor_args"]["youtube"]["player_client"],
                         list(YoutubeIE._DEFAULT_JSLESS_CLIENTS))

    def test_bundled_runtime_works_without_path(self):
        runtime = self.root / "runtimes" / "node.exe"
        runtime.parent.mkdir()
        runtime.write_bytes(b"fixture")
        with patch.object(d.sys, "_MEIPASS", str(self.root), create=True), \
             patch.object(d.shutil, "which", return_value=None):
            self.assertEqual(d._ydl_js_runtimes(), {"node": {"path": str(runtime)}})

    def test_metadata_reset_retries_without_curl(self):
        clients = [MagicMock(), MagicMock()]
        clients[0].extract_info.side_effect = DownloadError("curl: (56) Connection closed abruptly")
        clients[1].extract_info.return_value = {"id": "fixture"}
        used = []

        @contextlib.contextmanager
        def ydl(opts):
            used.append(dict(opts))
            yield clients[len(used) - 1]

        with patch.object(d, "_ydl_storage_opts", return_value={}), \
             patch.object(d, "_ensure_youtube_cookiefile", return_value=None), \
             patch.object(d, "get_impersonate_target", return_value="chrome"), \
             patch.object(d, "_youtube_dl", side_effect=ydl):
            self.assertEqual(d.fetch_video_info(URL)["id"], "fixture")
        self.assertIn("impersonate", used[0])
        self.assertNotIn("impersonate", used[1])

    def test_download_retries_with_new_session_even_when_none_cached(self):
        stack, attempt = self.download_context(
            [DownloadError(AGE_ERROR), (self.source, {})], [None, self.cookiefile])
        with stack:
            self.assertEqual(d.download_video(URL, self.root), self.source)
        self.assertEqual(attempt.call_count, 2)
        self.assertNotIn("cookiefile", attempt.call_args_list[0].args[1])
        opts = attempt.call_args_list[1].args[1]
        self.assertEqual(opts["cookiefile"], str(self.cookiefile))
        self.assertEqual(opts["extractor_args"]["youtube"]["player_client"],
                         d._with_youtube_authed_clients({})["extractor_args"]["youtube"]["player_client"])

    def test_rejected_account_gets_age_guidance_without_anonymous_retries(self):
        stack, attempt = self.download_context(
            [DownloadError(AGE_ERROR), DownloadError(AGE_ERROR)],
            [self.cookiefile, self.cookiefile])
        with stack, self.assertRaisesRegex(RuntimeError, "по возрасту"):
            d.download_video(URL, self.root)
        self.assertEqual(attempt.call_count, 2)

    def test_missing_session_gets_actionable_error(self):
        stack, attempt = self.download_context([DownloadError(AGE_ERROR)], [None, None])
        with stack, self.assertRaisesRegex(RuntimeError, "TubeSave на странице"):
            d.download_video(URL, self.root)
        self.assertEqual(attempt.call_count, 1)

    def test_cached_account_is_not_replaced_before_authenticated_attempt(self):
        stack, attempt = self.download_context(
            [DownloadError(AGE_ERROR), (self.source, {})], [self.cookiefile])
        with stack, patch.object(d, "_cookie_file_has_youtube_auth", return_value=True), \
             patch.object(d, "_extract_youtube_cookies_from_browsers") as browsers:
            self.assertEqual(d.download_video(URL, self.root), self.source)
        browsers.assert_not_called()
        self.assertEqual(attempt.call_args_list[1].args[1]["cookiefile"], str(self.cookiefile))

    def test_format_fallback_retains_authentication(self):
        stack, attempt = self.download_context(
            [DownloadError(AGE_ERROR), DownloadError("Requested format is not available"),
             (self.source, {})], [self.cookiefile])
        with stack, patch.object(d, "_cookie_file_has_youtube_auth", return_value=True):
            self.assertEqual(d.download_video(URL, self.root), self.source)
        self.assertEqual(attempt.call_count, 3)
        for call in attempt.call_args_list[1:]:
            self.assertEqual(call.args[1]["cookiefile"], str(self.cookiefile))

    def test_cdn_error_is_not_reported_as_old_age_error(self):
        stack, attempt = self.download_context(
            [DownloadError(AGE_ERROR), DownloadError("Requested format is not available"),
             DownloadError("HTTP Error 403: Forbidden")], [self.cookiefile])
        with stack, patch.object(d, "_cookie_file_has_youtube_auth", return_value=True), \
             self.assertRaisesRegex(DownloadError, "403"):
            d.download_video(URL, self.root)
        self.assertEqual(attempt.call_count, 3)

    def test_metadata_fetch_retries_with_session(self):
        clients = [MagicMock(), MagicMock()]
        clients[0].extract_info.side_effect = DownloadError(AGE_ERROR)
        clients[1].extract_info.return_value = {"id": "fixture", "age_limit": 18}
        @contextlib.contextmanager
        def ydl(opts):
            used.append(dict(opts))
            yield clients[len(used) - 1]
        used = []
        with patch.object(d, "_ydl_storage_opts", return_value={}), \
             patch.object(d, "_ensure_youtube_cookiefile", side_effect=[None, self.cookiefile]), \
             patch.object(d, "_youtube_dl", side_effect=ydl):
            self.assertEqual(d.fetch_video_info(URL)["age_limit"], 18)
        self.assertEqual(used[1]["cookiefile"], str(self.cookiefile))

    def test_browser_search_prefers_authenticated_profile(self):
        guest = d._cookies_payload_to_jar('VISITOR_INFO1_LIVE=fake')
        signed_in = d._cookies_payload_to_jar('LOGIN_INFO=fake; SAPISID=fake')
        with patch.object(d, "_youtube_cookie_file", return_value=self.cookiefile), \
             patch.object(d, "_browser_cookie_specs", return_value=[("firefox", None, "Firefox"),
                                                                     ("edge", None, "Edge")]), \
             patch.object(d, "_browser_profile_exists", return_value=True), \
             patch("yt_dlp.cookies.extract_cookies_from_browser", side_effect=[guest, signed_in]), \
             patch.object(d, "_save_cookie_jar", return_value=True) as save:
            self.assertTrue(d._extract_youtube_cookies_from_browsers(force=True))
        self.assertIs(save.call_args.args[0], signed_in)

    def test_incoming_payload_cannot_overwrite_saved_session(self):
        good = d._cookies_payload_to_jar('LOGIN_INFO=good; SAPISID=good')
        d._save_cookie_jar(good, self.cookiefile)
        before = self.cookiefile.read_bytes()
        with patch.object(d, "_youtube_cookie_file", return_value=self.cookiefile):
            selected = d._ensure_youtube_cookiefile('LOGIN_INFO=old; SAPISID=old')
        self.assertNotEqual(selected, self.cookiefile)
        self.assertEqual(self.cookiefile.read_bytes(), before)
        self.assertTrue(selected.is_file())

    def test_stale_browser_session_retries_saved_session(self):
        stale = self.root / "browser.txt"
        stack, attempt = self.download_context(
            [DownloadError(AGE_ERROR), DownloadError(AGE_ERROR), (self.source, {})], [stale])
        with stack, patch.object(d, "_cookie_file_has_youtube_auth", return_value=True), \
             patch.object(d, "_youtube_saved_session_alternative", return_value=self.cookiefile):
            self.assertEqual(d.download_video(URL, self.root), self.source)
        self.assertEqual(attempt.call_count, 3)
        self.assertEqual(attempt.call_args_list[1].args[1]["cookiefile"], str(stale))
        self.assertEqual(attempt.call_args_list[2].args[1]["cookiefile"], str(self.cookiefile))

    def test_guest_payload_does_not_replace_signed_in_session(self):
        d._save_cookie_jar(d._cookies_payload_to_jar('LOGIN_INFO=good; SAPISID=good'), self.cookiefile)
        with patch.object(d, "_youtube_cookie_file", return_value=self.cookiefile):
            self.assertEqual(d._ensure_youtube_cookiefile('VISITOR_INFO1_LIVE=guest'), self.cookiefile)

    def test_netscape_import_does_not_write_to_saved_session(self):
        self.cookiefile.write_bytes(b"saved")
        raw = '# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t0\tSAPISID\tfake\n'
        with patch.object(d, "_youtube_cookie_file", return_value=self.cookiefile):
            jar = d._cookies_payload_to_jar(raw)
        self.assertEqual(len(jar), 1)
        self.assertEqual(self.cookiefile.read_bytes(), b"saved")


if __name__ == "__main__":
    unittest.main()
