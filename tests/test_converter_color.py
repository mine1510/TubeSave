"""Verify color handling through the local converter and bundled FFmpeg."""

import subprocess
import tempfile
import unittest
from pathlib import Path
from threading import Event

from converter import convert_to_mp4
from downloader import get_ffmpeg_location


class ConverterColorTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.folder = Path(work.name)
        self.ffmpeg = get_ffmpeg_location()

    def ffmpeg_run(self, *args):
        result = subprocess.run([self.ffmpeg, "-hide_banner", *args], capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
        return result

    def fixture(self, name, levels, *, transfer="bt709", hdr_gamut=True):
        path = self.folder / f"{name}.mov"
        hdr = transfer != "bt709"
        pixel_format = "yuv420p10le" if hdr else "yuv444p"
        color_range = "limited" if hdr else "full"
        if hdr:
            matrix, primaries = ("bt2020nc", "bt2020") if hdr_gamut else ("unknown", "unknown")
            codec = [
                "-c:v", "libx265", "-preset", "ultrafast", "-tag:v", "hvc1",
                "-x265-params", "pools=none:frame-threads=1:log-level=error",
            ]
        else:
            matrix = primaries = "bt709"
            codec = ["-c:v", "libx264", "-qp", "0"]
        black, shadow, midtone, highlight = levels
        luma = f"if(lt(X,32),{black},if(lt(X,64),{shadow},if(lt(X,96),{midtone},{highlight})))"
        chroma = 512 if hdr else 128
        filters = (
            f"format={pixel_format},geq=lum='{luma}':cb={chroma}:cr={chroma},"
            f"setparams=range={color_range}:colorspace={matrix}:"
            f"color_primaries={primaries}:color_trc={transfer}"
        )
        self.ffmpeg_run(
            "-v", "error", "-f", "lavfi", "-i", "nullsrc=s=128x64:r=10:d=0.3",
            "-vf", filters, *codec, "-movflags", "+write_colr", str(path),
        )
        return path

    def display_levels(self, path):
        # Compare decoded samples in the same full-range grayscale representation.
        result = self.ffmpeg_run(
            "-v", "error", "-i", str(path), "-map", "0:V:0", "-frames:v", "1",
            "-vf", "scale=in_range=auto:out_range=pc,format=gray", "-f", "rawvideo", "-",
        )
        return [result.stdout[32 * 128 + x] for x in (16, 48, 80, 112)]

    def color_tags(self, path):
        result = self.ffmpeg_run(
            "-i", str(path), "-map", "0:V:0", "-vf", "showinfo=checksum=0",
            "-frames:v", "1", "-f", "null", "-",
        )
        return result.stderr.decode(errors="replace")

    def test_sdr_full_range_keeps_displayed_brightness(self):
        source = self.fixture("full-range", (0, 64, 128, 255))
        target = source.with_suffix(".mp4")
        convert_to_mp4(source, target, Event())

        self.assertIn("color_range:tv color_space:bt709 color_primaries:bt709 color_trc:bt709",
                      self.color_tags(target))
        for before, after in zip(self.display_levels(source), self.display_levels(target)):
            self.assertAlmostEqual(before, after, delta=2)

    def test_hdr_highlights_are_tone_mapped_to_sdr(self):
        for name, transfer, levels, has_gamut in (
            ("hlg", "arib-std-b67", (64, 300, 650, 900), True),
            ("pq", "smpte2084", (64, 250, 509, 723), True),
            ("pq-without-gamut", "smpte2084", (64, 250, 509, 723), False),
        ):
            with self.subTest(transfer=name):
                source = self.fixture(name, levels, transfer=transfer, hdr_gamut=has_gamut)
                target = source.with_suffix(".mp4")
                convert_to_mp4(source, target, Event())

                self.assertIn(f"color_trc:{transfer}", self.color_tags(source))
                self.assertIn("color_range:tv color_space:bt709 color_primaries:bt709 color_trc:bt709",
                              self.color_tags(target))
                black, shadow, midtone, highlight = self.display_levels(target)
                self.assertLessEqual(black, 2)
                self.assertLess(shadow, midtone)
                self.assertLess(midtone, highlight)
                self.assertGreater(midtone, 150)
                self.assertLess(midtone, 220)


if __name__ == "__main__":
    unittest.main()
