# -*- coding: utf-8 -*-
"""XDownloader 核心逻辑单元测试（纯本地，不需要访问外网）。"""
from __future__ import annotations

import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import core  # noqa: E402


class _Handler(BaseHTTPRequestHandler):
    routes = {}
    hits = []

    def do_GET(self):  # noqa: N802
        path = urlparse(self.path).path
        self.hits.append(self.path)
        route = self.routes.get(path)
        if route is None:
            self.send_response(404)
            self.end_headers()
            self.wfile.write(b"not found")
            return
        status, headers, body = route
        self.send_response(status)
        for k, v in headers.items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class _LocalServer:
    def __enter__(self):
        _Handler.routes = {}
        _Handler.hits = []
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def add(self, path: str, body: bytes, ctype: str = "application/octet-stream",
            status: int = 200):
        _Handler.routes[path] = (status, {"Content-Type": ctype}, body)


def _session() -> requests.Session:
    s = requests.Session()
    s.trust_env = False
    s.proxies = {}
    return s


class TestInputParsing(unittest.TestCase):
    def test_parse_various_links(self):
        text = "\n".join([
            "https://x.com/NASA/status/2138009661886365950?s=20",
            "https://twitter.com/esa/status/2137926636368465920/photo/1",
            "https://mobile.twitter.com/user/status/1111111111111",
            "https://vxtwitter.com/a/status/2222222222222",
            "https://fxtwitter.com/b/status/3333333333333",
            "https://x.com/i/web/status/4444444444444",
            "5555555555555",
            "# 注释行",
            "https://example.com/not-a-tweet",
            "https://x.com/NASA/status/2138009661886365950",  # 重复
        ])
        links, invalid = core.parse_input_text(text)
        ids = [tid for tid, _ in links]
        self.assertEqual(ids, [
            "2138009661886365950", "2137926636368465920", "1111111111111",
            "2222222222222", "3333333333333", "4444444444444", "5555555555555",
        ])
        self.assertEqual(invalid, ["https://example.com/not-a-tweet"])

    def test_original_photo_url(self):
        u = core.original_photo_url("https://pbs.twimg.com/media/ABC.jpg?name=large&format=jpg")
        self.assertIn("name=orig", u)
        self.assertIn("format=jpg", u)
        self.assertNotIn("name=large", u)
        u2 = core.original_photo_url("https://pbs.twimg.com/media/ABC?format=png")
        self.assertTrue(u2.endswith("?format=png&name=orig"))


class TestQualitySelection(unittest.TestCase):
    def _video_item(self):
        return {
            "type": "video", "width": 1920, "height": 1080,
            "url": "https://video.twimg.com/x/vid/1920x1080/top.mp4",
            "formats": [
                {"url": "https://video.twimg.com/x/pl/v.m3u8", "container": "m3u8"},
                {"url": "https://video.twimg.com/x/vid/480x270/a.mp4", "bitrate": 256000,
                 "container": "mp4", "codec": "h264"},
                {"url": "https://video.twimg.com/x/vid/640x360/b.mp4", "bitrate": 832000,
                 "container": "mp4", "codec": "h264"},
                {"url": "https://video.twimg.com/x/vid/1280x720/c.mp4", "bitrate": 2176000,
                 "container": "mp4", "codec": "h264"},
                {"url": "https://video.twimg.com/x/vid/1920x1080/top.mp4", "bitrate": 10368000,
                 "container": "mp4", "codec": "h264"},
            ],
        }

    def test_pick_highest_bitrate_mp4(self):
        url, is_hls, quality, w, h, br = core.pick_best_video(self._video_item())
        self.assertFalse(is_hls)
        self.assertTrue(url.endswith("/top.mp4"))
        self.assertEqual((w, h), (1920, 1080))
        self.assertEqual(br, 10368000)
        self.assertIn("1920x1080", quality)
        self.assertIn("10.4 Mbps", quality)

    def test_prefer_h264_over_higher_bitrate_hevc(self):
        item = {
            "type": "video", "width": 1920, "height": 1080,
            "url": "https://video.twimg.com/x/vid/1920x1080/h264.mp4",
            "formats": [
                {"url": "https://video.twimg.com/x/vid/1920x1080/h264.mp4",
                 "bitrate": 10368000, "container": "mp4", "codec": "h264"},
                {"url": "https://video.twimg.com/x/vid/1920x1080/hevc.mp4",
                 "bitrate": 15000000, "container": "mp4", "codec": "hevc"},
            ],
        }
        url, is_hls, *_ = core.pick_best_video(item)
        self.assertTrue(url.endswith("h264.mp4"))
        self.assertFalse(is_hls)

    def test_only_hevc_still_picked(self):
        item = {
            "type": "video", "width": 1280, "height": 720,
            "url": "https://video.twimg.com/x/vid/1280x720/hevc.mp4",
            "formats": [
                {"url": "https://video.twimg.com/x/vid/1280x720/hevc.mp4",
                 "bitrate": 5000000, "container": "mp4", "codec": "hevc"},
            ],
        }
        url, is_hls, *_ = core.pick_best_video(item)
        self.assertTrue(url.endswith("hevc.mp4"))
        self.assertFalse(is_hls)

    def test_hls_only_fallback(self):
        item = {
            "type": "video", "width": 1080, "height": 1920,
            "url": "https://video.twimg.com/x/pl/master.m3u8",
            "formats": [
                {"url": "https://video.twimg.com/x/pl/master.m3u8", "container": "m3u8"},
            ],
        }
        url, is_hls, quality, *_ = core.pick_best_video(item)
        self.assertTrue(is_hls)
        self.assertIn("m3u8", url)

    def test_gif_single_mp4_zero_bitrate(self):
        item = {
            "type": "gif", "width": 480, "height": 360,
            "url": "https://video.twimg.com/tweet_video/GIF.mp4",
            "formats": [
                {"url": "https://video.twimg.com/tweet_video/GIF.mp4", "bitrate": 0,
                 "container": "mp4", "codec": "h264"},
            ],
        }
        url, is_hls, quality, w, h, br = core.pick_best_video(item)
        self.assertTrue(url.endswith("GIF.mp4"))
        self.assertFalse(is_hls)
        self.assertEqual((w, h), (480, 360))

    def test_build_media_jobs_mixed(self):
        tweet = {
            "media": {"all": [
                {"type": "photo", "url": "https://pbs.twimg.com/media/P1.jpg?name=large",
                 "width": 2016, "height": 1323, "format": "jpg"},
                self._video_item(),
                {"type": "gif", "width": 480, "height": 360,
                 "url": "https://video.twimg.com/tweet_video/G.mp4",
                 "formats": [{"url": "https://video.twimg.com/tweet_video/G.mp4",
                              "bitrate": 0, "container": "mp4", "codec": "h264"}]},
            ]}
        }
        jobs = core.build_media_jobs(tweet)
        self.assertEqual([j.kind for j in jobs], ["photo", "video", "gif"])
        self.assertIn("name=orig", jobs[0].url)
        self.assertEqual(jobs[0].ext, "jpg")
        self.assertTrue(jobs[1].url.endswith("top.mp4"))
        self.assertEqual(jobs[1].bitrate, 10368000)
        self.assertTrue(jobs[2].url.endswith("G.mp4"))

    def test_master_and_audio_playlist_parsing(self):
        master = """#EXTM3U
#EXT-X-MEDIA:NAME="Audio",TYPE=AUDIO,GROUP-ID="audio-32000",AUTOSELECT=YES,URI="/a/32.m3u8"
#EXT-X-MEDIA:NAME="Audio",TYPE=AUDIO,GROUP-ID="audio-128000",AUTOSELECT=YES,URI="/a/128.m3u8"
#EXT-X-STREAM-INF:AVERAGE-BANDWIDTH=100000,BANDWIDTH=177711,RESOLUTION=320x400
/v/320.m3u8
#EXT-X-STREAM-INF:AVERAGE-BANDWIDTH=900000,BANDWIDTH=1475578,RESOLUTION=1080x1350
/v/1080.m3u8
"""
        variants = core.parse_master_playlist(master, "https://video.twimg.com/x/pl/m.m3u8")
        self.assertEqual([v["bandwidth"] for v in variants], [1475578, 177711])
        self.assertEqual(variants[0]["resolution"], "1080x1350")
        self.assertEqual(variants[0]["url"], "https://video.twimg.com/v/1080.m3u8")
        audios = core.parse_audio_renditions(master, "https://video.twimg.com/x/pl/m.m3u8")
        self.assertEqual(audios[0], "https://video.twimg.com/a/128.m3u8")


class TestDownloads(unittest.TestCase):
    def test_download_photo_direct(self):
        payload = b"\xff\xd8\xff\xe0" + b"photo-bytes" * 1000
        with _LocalServer() as srv:
            srv.add("/media/P1.jpg", payload, "image/jpeg")
            job = core.MediaJob(kind="photo", url=srv.base + "/media/P1.jpg?name=orig", ext="jpg")
            calls = []
            with tempfile.TemporaryDirectory() as tmp:
                out = core.download_media(job, Path(tmp), "123", [_session()],
                                          lambda f, d, t: calls.append((f, d, t)))
                self.assertEqual(out.name, "123.jpg")
                self.assertEqual(out.read_bytes(), payload)
                self.assertEqual(calls[-1][0], 1.0)
                self.assertEqual(calls[-1][2], len(payload))

    def test_download_photo_content_type_extension(self):
        with _LocalServer() as srv:
            srv.add("/p.png", b"\x89PNG" + b"x" * 100, "image/png")
            job = core.MediaJob(kind="photo", url=srv.base + "/p.png?name=orig", ext="jpg")
            with tempfile.TemporaryDirectory() as tmp:
                out = core.download_media(job, Path(tmp), "456", [_session()])
                self.assertEqual(out.name, "456.png")

    def test_download_hls_fmp4_concat_picks_highest(self):
        init_hi, s1_hi, s2_hi = b"INIT_HI", b"SEG1_HI", b"SEG2_HI"
        init_lo, s1_lo = b"INIT_LO", b"SEG1_LO"
        master = """#EXTM3U
#EXT-X-STREAM-INF:BANDWIDTH=200000,RESOLUTION=480x600
low.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=1475578,RESOLUTION=1080x1350
high.m3u8
"""
        high = """#EXTM3U
#EXT-X-MAP:URI="high_init.mp4"
#EXTINF:3.0,
high_s1.m4s
#EXTINF:3.0,
high_s2.m4s
#EXT-X-ENDLIST
"""
        low = """#EXTM3U
#EXT-X-MAP:URI="low_init.mp4"
#EXTINF:3.0,
low_s1.m4s
#EXT-X-ENDLIST
"""
        with _LocalServer() as srv:
            srv.add("/master.m3u8", master.encode(), "application/vnd.apple.mpegurl")
            srv.add("/high.m3u8", high.encode(), "application/vnd.apple.mpegurl")
            srv.add("/low.m3u8", low.encode(), "application/vnd.apple.mpegurl")
            srv.add("/high_init.mp4", init_hi)
            srv.add("/high_s1.m4s", s1_hi)
            srv.add("/high_s2.m4s", s2_hi)
            srv.add("/low_init.mp4", init_lo)
            srv.add("/low_s1.m4s", s1_lo)
            calls = []
            with tempfile.TemporaryDirectory() as tmp:
                out = core.download_hls_video(
                    srv.base + "/master.m3u8", Path(tmp), "999", [_session()],
                    lambda f, b, t: calls.append((f, b)),
                )
                self.assertEqual(out.name, "999.mp4")
                self.assertEqual(out.read_bytes(), init_hi + s1_hi + s2_hi)
                self.assertAlmostEqual(calls[-1][0], 1.0)

    def test_find_existing_and_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            self.assertIsNone(core.find_existing(d, "123"))
            (d / "123.jpg").write_bytes(b"xx")
            (d / "123.mp4.part").write_bytes(b"partial")
            self.assertEqual(core.find_existing(d, "123").name, "123.jpg")
            self.assertEqual(core.media_base_name("123", 1, 1), "123")
            self.assertEqual(core.media_base_name("123", 2, 3), "123_2")
            tm = core.TweetMedia(input_url="x", tweet_id="123", author="NASA")
            self.assertEqual(core.tweet_folder_name(tm), "NASA_123")


class TestFfmpegMerge(unittest.TestCase):
    """回归测试：_run_ffmpeg 合并「纯视频 mp4 + 纯音频 mp4」不能带 HLS 专属参数。"""

    def test_merge_video_and_audio_mp4(self):
        import subprocess

        ff = core.find_ffmpeg()
        if not ff:
            self.skipTest("ffmpeg not available")
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            v = d / "v.mp4"
            a = d / "a.mp4"
            subprocess.run(
                [ff, "-y", "-loglevel", "error", "-f", "lavfi",
                 "-i", "testsrc=duration=1:size=160x120:rate=10",
                 "-c:v", "mpeg4", "-pix_fmt", "yuv420p", str(v)],
                capture_output=True, timeout=120)
            subprocess.run(
                [ff, "-y", "-loglevel", "error", "-f", "lavfi",
                 "-i", "sine=frequency=440:duration=1", "-c:a", "aac", str(a)],
                capture_output=True, timeout=120)
            if not (v.exists() and a.exists()):
                self.skipTest("ffmpeg lavfi unavailable")
            out = d / "out.mp4"
            self.assertTrue(core._run_ffmpeg(ff, [v, a], out))
            self.assertGreater(out.stat().st_size, 0)
            info = subprocess.run([ff, "-hide_banner", "-i", str(out)],
                                  capture_output=True, text=True, errors="replace").stderr
            self.assertIn("Video:", info)
            self.assertIn("Audio:", info)


if __name__ == "__main__":
    unittest.main()
