"""Offline format-selection regressions for YouTube automatic dubbing."""
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch

import downloader as d


URL = "https://www.youtube.com/watch?v=BaW_jenozKc"


def track(identifier, *, language=None, preference=None, ext="m4a", note="", **extra):
    return {
        "format_id": identifier, "url": f"https://example.invalid/{identifier}",
        "ext": ext, "protocol": "https", "vcodec": "none",
        "acodec": "mp4a.40.2" if ext == "m4a" else "opus",
        "language": language, "language_preference": preference,
        "format_note": note, **extra,
    }


VIDEO = track("video", vcodec="avc1", acodec="none", ext="mp4",
              width=1920, height=1080)


class OriginalAudioTests(unittest.TestCase):
    def test_download_options_enable_guard_for_video_and_audio(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder, \
             patch.object(d, "_ydl_storage_opts", return_value={}), \
             patch.object(d, "_ydl_js_runtimes", return_value={}):
            for audio_only in (False, True):
                for site in ("youtube", "vk"):
                    opts = d.build_ydl_opts(Path(folder), site=site,
                                            audio_only=audio_only, impersonate=False)
                    self.assertEqual(bool(opts.get("_tubesave_original_audio")),
                                     site == "youtube")

    def select(self, formats, *, audio_only=False, fallback=False):
        spec = (d.fallback_format_selector(url=URL, audio_only=audio_only) if fallback
                else d.format_selector(site="youtube", audio_only=audio_only))
        with d._youtube_dl({
            "quiet": True, "format": spec, "_tubesave_original_audio": True,
            "format_sort": d.format_sort_keys(), "format_sort_force": True,
        }) as ydl:
            info = ydl.process_ie_result({
                "id": "fixture", "title": "Fixture", "extractor": "youtube",
                "webpage_url": URL, "formats": [dict(f) for f in formats],
            }, download=False)
        return [f["format_id"] for f in info.get("requested_formats", [info])]

    def test_original_beats_default_higher_bitrate_dub(self):
        for audio_only in (False, True):
            for fallback in (False, True):
                with self.subTest(audio_only=audio_only, fallback=fallback):
                    result = self.select([
                        VIDEO,
                        track("original", language="ja", preference=10, abr=64),
                        track("dub", language="ru", preference=5, abr=256),
                    ], audio_only=audio_only, fallback=fallback)
                    self.assertEqual(result, ["original"] if audio_only
                                     else ["video", "original"])

    def test_original_opus_beats_dubbed_m4a(self):
        for audio_only in (False, True):
            result = self.select([
                VIDEO, track("original", language="en", preference=10, ext="webm"),
                track("dub", language="ru", preference=5),
            ], audio_only=audio_only)
            self.assertIn("original", result)
            self.assertNotIn("dub", result)

    def test_muxed_dub_cannot_bypass_filter(self):
        result = self.select([
            VIDEO, track("original", language="en", preference=10),
            track("muxed-dub", language="ru", preference=5, ext="mp4",
                  vcodec="avc1", width=3840, height=2160),
        ])
        self.assertEqual(result, ["video", "original"])

    def test_original_marker_and_same_language_other_transport(self):
        result = self.select([
            VIDEO,
            track("original-hls", language="en", note="English (original)",
                  ext="webm", protocol="m3u8_native"),
            track("original-https", language="en"),
            track("dub", language="ru", preference=5),
        ], fallback=True)
        self.assertEqual(result, ["video", "original-https"])

    def test_transport_fallback_keeps_hls_original_over_https_dub(self):
        result = self.select([
            VIDEO,
            track("original-hls", language="en", preference=10,
                  protocol="m3u8_native", ext="webm"),
            track("dub-https", language="ru", preference=5),
        ], fallback=True)
        self.assertEqual(result, ["video", "original-hls"])

    def test_unmarked_single_track_still_downloads(self):
        self.assertEqual(self.select([VIDEO, track("audio")]), ["video", "audio"])

    def test_ambiguous_languages_and_explicit_dub_fail_safely(self):
        for audio in ([track("en", language="en"), track("ru", language="ru")],
                      [track("dub", language="ru", note="Russian auto-dubbed")]):
            with self.subTest(audio=audio):
                with self.assertRaisesRegex(d.yt_dlp.utils.DownloadError,
                                            "оригинальную аудиодорожку"):
                    self.select([VIDEO, *audio])

    def test_other_sites_keep_existing_selection(self):
        with d._youtube_dl({"quiet": True, "format": "ba/b"}) as ydl:
            result = list(ydl.format_selector({"formats": [
                track("dub", language="ru", note="dubbed"),
            ], "incomplete_formats": True}))
        self.assertEqual(result[0]["format_id"], "dub")


if __name__ == "__main__":
    unittest.main()
