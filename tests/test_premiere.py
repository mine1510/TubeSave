"""Offline integration checks using the same FFmpeg bundled in the app."""
import hashlib
import subprocess
import tempfile
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch

import downloader as d


class PremiereConversionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def fixture(self, video="libvpx-vp9", audio="libopus", *, deep=False, hdr=False):
        path = self.root / "source.mkv"
        cmd = [d.get_ffmpeg_location(), "-y", "-hide_banner", "-loglevel", "error",
               "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=30000/1001"]
        if audio:
            cmd += ["-f", "lavfi", "-i", "sine=frequency=1000:sample_rate=48000"]
        cmd += ["-t", "0.3", "-c:v", video, "-pix_fmt", "yuv420p10le" if deep else "yuv420p"]
        if audio:
            cmd += ["-c:a", audio]
        if hdr:
            cmd += ["-vf", "setparams=color_primaries=bt2020:color_trc=smpte2084:colorspace=bt2020nc",
                    "-color_primaries", "bt2020", "-color_trc", "smpte2084", "-colorspace", "bt2020nc"]
        cmd.append(str(path))
        subprocess.run(cmd, check=True, capture_output=True)
        return path

    def assert_decodes(self, path):
        result = subprocess.run([d.get_ffmpeg_location(), "-v", "error", "-i", str(path),
                                 "-map", "0:v:0", "-f", "null", "-"], capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))

    def test_compatible_mp4_is_untouched(self):
        source = self.fixture("libx264", "aac")
        path = source.with_suffix(".mp4")
        subprocess.run([d.get_ffmpeg_location(), "-v", "error", "-i", str(source),
                        "-c", "copy", str(path)], check=True, capture_output=True)
        before = path.read_bytes()
        self.assertEqual(d.ensure_premiere_compatible(path), path)
        self.assertEqual(path.read_bytes(), before)

    def test_vp9_opus_converts_to_single_output(self):
        source = self.fixture()
        result = d.ensure_premiere_compatible(source)
        streams = d._premiere_probe(result)
        self.assertEqual((streams["video"], streams["audio"], streams["pixel"]),
                         ("h264", "aac", "yuv420p"))
        self.assertIn("160x90", streams["details"])
        self.assertIn("29.97 fps", streams["details"])
        self.assertFalse(source.exists())
        self.assertEqual(list(self.root.iterdir()), [result])
        self.assert_decodes(result)

    def test_av1_video_without_audio(self):
        result = d.ensure_premiere_compatible(self.fixture("libaom-av1", None))
        self.assertEqual(d._premiere_probe(result)["video"], "h264")
        self.assertEqual(d._premiere_probe(result)["audio"], "")
        self.assert_decodes(result)

    def test_h264_opus_preserves_video_packets(self):
        source = self.fixture("libx264", "libopus")
        def video_hash(path):
            return subprocess.run([d.get_ffmpeg_location(), "-v", "error", "-i", str(path),
                                   "-map", "0:v:0", "-c", "copy", "-f", "hash", "-"],
                                  check=True, capture_output=True).stdout
        original = video_hash(source)
        result = d.ensure_premiere_compatible(source)
        self.assertEqual(original, video_hash(result))
        self.assertEqual(d._premiere_probe(result)["audio"], "aac")

    def test_hdr_ten_bit_to_prores_preserves_color_tags(self):
        source = self.fixture("libaom-av1", deep=True, hdr=True)
        result = d.ensure_premiere_compatible(source)
        streams = d._premiere_probe(result)
        self.assertEqual(result.suffix, ".mov")
        self.assertEqual(streams["video"], "prores")
        self.assertEqual(streams["pixel"], "yuv422p10le")
        self.assertIn("bt2020", streams["details"])
        self.assertIn("smpte2084", streams["details"])
        self.assert_decodes(result)

    def test_failed_conversion_preserves_original_and_cleans_copy(self):
        source = self.fixture()
        with patch.object(d, "_run_ffmpeg_replace", return_value=False):
            with self.assertRaises(RuntimeError):
                d.ensure_premiere_compatible(source)
        self.assertTrue(source.exists())
        self.assertEqual(list(self.root.glob("*.premiere-*")), [])

    def test_cancel_during_conversion_cleans_copy(self):
        source = self.fixture()
        with patch.object(d, "_run_ffmpeg_replace", side_effect=d.DownloadCancelled):
            with self.assertRaises(d.DownloadCancelled):
                d.ensure_premiere_compatible(source)
        self.assertEqual(list(self.root.glob("*.premiere-*")), [])

    def test_pre_cancelled_starts_no_process(self):
        event = Event()
        event.set()
        with patch.object(d.subprocess, "Popen") as popen:
            with self.assertRaises(d.DownloadCancelled):
                d.ensure_premiere_compatible(self.root / "missing.mp4", event)
        popen.assert_not_called()

    def test_invalid_input_fails_instead_of_claiming_compatibility(self):
        path = self.root / "bad.mp4"
        path.write_bytes(b"not a video")
        with self.assertRaises(RuntimeError):
            d.ensure_premiere_compatible(path)

    def test_youtube_download_returns_editing_copy(self):
        source = self.fixture()
        source = source.rename(self.root / "Short [ik7ow3IIjeY].mkv")
        cover_path = source.with_suffix(".jpg")
        cover_path.write_bytes(b"cover")
        unrelated = self.root / "another.jpg"
        unrelated.write_bytes(b"keep")
        info = {"title": "offline fixture"}
        with patch.object(d, "build_ydl_opts", return_value={}), \
             patch.object(d, "_ensure_youtube_cookiefile", return_value=None), \
             patch.object(d, "_try_download", return_value=(source, info)), \
             patch.object(d, "embed_thumbnail") as cover:
            result = d.download_video("https://www.youtube.com/watch?v=BaW_jenozKc", self.root)
        self.assertEqual(d._premiere_probe(result)["video"], "h264")
        self.assertNotEqual(result, source)
        self.assertFalse(source.exists())
        self.assertFalse(cover_path.exists())
        self.assertTrue(unrelated.exists())
        cover.assert_not_called()

    def test_incompatible_mp4_replaced_in_place_and_repeat_is_unchanged(self):
        source = self.fixture("libaom-av1", "libopus")
        path = source.with_suffix(".mp4")
        subprocess.run([d.get_ffmpeg_location(), "-v", "error", "-i", str(source),
                        "-c", "copy", str(path)], check=True, capture_output=True)
        source.unlink()
        result = d.ensure_premiere_compatible(path)
        self.assertEqual(result, path)
        self.assertEqual(list(self.root.iterdir()), [path])
        converted = path.read_bytes()
        self.assertEqual(d.ensure_premiere_compatible(path), path)
        self.assertEqual(path.read_bytes(), converted)
        self.assert_decodes(path)

    def test_failed_validation_does_not_replace_source(self):
        source = self.fixture()
        original = source.read_bytes()
        actual_probe = d._premiere_probe
        with patch.object(d, "_premiere_probe", side_effect=lambda path, event: (
            actual_probe(path, event) if path == source else {"video": "invalid"}
        )):
            with self.assertRaises(RuntimeError):
                d.ensure_premiere_compatible(source)
        self.assertEqual(source.read_bytes(), original)
        self.assertEqual(list(self.root.iterdir()), [source])

    def test_existing_destination_is_not_overwritten(self):
        source = self.fixture()
        existing = source.with_suffix(".mp4")
        existing.write_bytes(b"existing video")
        with self.assertRaises(RuntimeError):
            d.ensure_premiere_compatible(source)
        self.assertTrue(source.exists())
        self.assertEqual(existing.read_bytes(), b"existing video")

    def test_cover_lookup_and_cleanup_do_not_touch_other_downloads(self):
        video = self.root / "Short [ik7ow3IIjeY].mp4"
        unrelated = self.root / "Short [other].jpg"
        unrelated.write_bytes(b"keep")
        self.assertIsNone(d._find_sidecar_thumbnail(video))
        for extension in (".jpg", ".webp", ".png"):
            video.with_suffix(extension).write_bytes(b"cover")
        d._cleanup_sidecar_images(video, None)
        self.assertEqual(list(self.root.iterdir()), [unrelated])

    def test_youtube_video_does_not_download_unused_cover(self):
        with patch.object(d, "_ydl_storage_opts", return_value={}), \
             patch.object(d, "_ydl_js_runtimes", return_value={}):
            opts = d.build_ydl_opts(self.root, site="youtube", impersonate=False)
            self.assertFalse(opts["writethumbnail"])
            self.assertEqual(opts["postprocessors"], [])
            audio = d.build_ydl_opts(self.root, site="youtube", audio_only=True,
                                     impersonate=False)
            self.assertTrue(audio["writethumbnail"])

    def test_audio_download_does_not_run_video_conversion(self):
        audio = self.root / "audio.m4a"
        audio.write_bytes(b"audio fixture")
        with patch.object(d, "build_ydl_opts", return_value={}), \
             patch.object(d, "_ensure_youtube_cookiefile", return_value=None), \
             patch.object(d, "_try_download", return_value=(audio, {})), \
             patch.object(d, "embed_thumbnail", return_value=audio), \
             patch.object(d, "ensure_premiere_compatible") as convert:
            self.assertEqual(d.download_video("https://youtu.be/BaW_jenozKc", self.root,
                                             audio_only=True), audio)
        convert.assert_not_called()


if __name__ == "__main__":
    unittest.main()
