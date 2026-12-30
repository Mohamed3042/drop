import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))
import drop


class Links(unittest.TestCase):
    def test_link_in_shared_text(self):
        self.assertEqual(drop.find_link("Look at this! https://x.com/a/status/1?s=46."), "https://x.com/a/status/1?s=46")

    def test_link_from_the_shortcut(self):
        import base64
        sent = "b64:" + base64.b64encode("Schau; rm -rf ~ https://x.com/a/status/1".encode()).decode()
        self.assertEqual(drop.find_link(sent), "https://x.com/a/status/1")
        with self.assertRaises(drop.Stop):
            drop.find_link("b64:%%%")

    def test_refuses_what_is_not_public(self):
        for bad in ("hello", "", "http://192.168.1.1/x", "http://localhost/x", "https://nas.local/v", "file:///etc/passwd",
                    "http://localhost./x", "http://0x7f.1/x", "http://127.1/x", "http://[::ffff:192.168.1.1]/x", "http://[::1/x"):
            with self.assertRaises(drop.Stop):
                drop.find_link(bad)

    def test_link_in_capitals(self):
        self.assertEqual(drop.find_link("HTTPS://X.com/a/status/1"), "HTTPS://X.com/a/status/1")

    def test_reddit_hosts(self):
        self.assertTrue(drop.is_reddit("https://www.reddit.com/r/a/comments/b/c"))
        self.assertTrue(drop.is_reddit("https://redd.it/b"))
        self.assertFalse(drop.is_reddit("https://notreddit.com/r/a"))


class Reddit(unittest.TestCase):
    PAGE = '<title>x</title><a href="https://v.redd.it/link"></a><x src="https://v.redd.it/a2mdj5d57qyc1/HLS">'

    def test_finds_stream_and_skips_the_placeholder(self):
        self.assertEqual(drop.reddit_stream("https://www.reddit.com/r/a/comments/b/c/?x=1", lambda u: (u, self.PAGE)),
                         ("https://v.redd.it/a2mdj5d57qyc1/DASHPlaylist.mpd", "C"))

    def test_short_link_follows_to_the_post(self):
        asked = []
        def get(url):
            asked.append(url)
            return ("https://www.reddit.com/r/a/comments/b/c/" if "/s/" in url else url), self.PAGE
        drop.reddit_stream("https://www.reddit.com/r/a/s/XyZ", get)
        self.assertEqual(asked[-1], "https://embed.reddit.com/r/a/comments/b/c/")

    def test_post_without_a_video(self):
        with self.assertRaises(drop.Stop):
            drop.reddit_stream("https://www.reddit.com/r/a/comments/b/c/", lambda u: (u, "<p>text"))


class Fit(unittest.TestCase):
    def seen(self, **more):
        return {"video": "h264", "audio": "aac", "tag": "avc1", "pictures": 1, "width": 1920, "height": 1080, "pixels": "yuv420p", "box": "mov,mp4,m4a,3gp,3g2,mj2", "seconds": 5, **more}

    def test_leaves_a_good_file_alone(self):
        self.assertIsNone(drop.plan(self.seen(), {"libx264"}))
        self.assertIsNone(drop.plan(self.seen(audio=None), {"libx264"}))

    def test_wrong_hevc_tag_is_only_relabelled(self):
        self.assertEqual(drop.plan(self.seen(video="hevc", tag="hev1"), set())[0][:4], ["-c:v", "copy", "-tag:v", "hvc1"])

    def test_second_picture_is_dropped_without_a_conversion(self):
        self.assertEqual(drop.plan(self.seen(pictures=2), set())[0], ["-c:v", "copy", "-c:a", "copy"])

    def test_wrong_box_is_repacked_and_converted_only_if_that_fails(self):
        for box in ("matroska,webm", "mpegts", "flv"):
            attempts = drop.plan(self.seen(box=box), {"libx264"})
            self.assertEqual([a[1] for a in attempts], ["copy", "libx264"], box)

    def test_pictures_photos_cannot_play_are_converted(self):
        for video, pixels in (("h264", "yuv420p10le"), ("h264", "yuv422p"), ("hevc", "yuv444p")):
            self.assertEqual(drop.plan(self.seen(video=video, tag="hvc1", pixels=pixels), {"libx264"})[0][1], "libx264")
        self.assertIsNone(drop.plan(self.seen(video="hevc", tag="hvc1", pixels="yuv420p10le"), set()))

    def test_vp9_and_opus_are_converted_with_the_phones_chip_first(self):
        attempts = drop.plan(self.seen(video="vp9", audio="opus"), {"hevc_videotoolbox", "h264_videotoolbox", "libx264"})
        self.assertEqual([a[1] for a in attempts], ["hevc_videotoolbox", "h264_videotoolbox", "libx264"])
        self.assertIn("aac", attempts[0])


class TheWindow(unittest.TestCase):
    def setUp(self):
        import tempfile, os
        self.folder = tempfile.TemporaryDirectory()
        self.page = os.path.join(self.folder.name, "index.html")
        Path(self.page).write_text("<p>page")
        self.film = os.path.join(self.folder.name, "film.mp4")
        Path(self.film).write_bytes(bytes(range(200)))
        self.window = drop.Window()
        self.window.open(self.page)
        self.port = self.window.server.server_address[1]

    def tearDown(self):
        self.window.close(0)
        self.folder.cleanup()

    def ask(self, path, method="GET", **headers):
        import http.client
        line = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        line.request(method, path, headers={"Host": "localhost:%d" % self.port, **headers})
        answer = line.getresponse()
        return answer.status, answer.read()

    def test_state_only_moves_forward(self):
        self.window.tell("catch", 0.5)
        self.window.tell("catch", 0.2)
        import json
        self.assertEqual(json.loads(self.ask("/state")[1])["p"], 0.5)

    def test_video_whole_and_in_parts(self):
        self.assertEqual(self.ask("/video.mp4")[0], 404)
        self.window.files["/video.mp4"] = self.film
        self.assertEqual(self.ask("/video.mp4"), (200, bytes(range(200))))
        self.assertEqual(self.ask("/video.mp4", Range="bytes=0-1"), (206, b"\x00\x01"))
        self.assertEqual(self.ask("/video.mp4", Range="bytes=198-"), (206, bytes([198, 199])))
        self.assertEqual(self.ask("/video.mp4", Range="bytes=500-")[0], 416)

    def test_no_other_files_and_no_foreign_names(self):
        self.assertEqual(self.ask("/../film.mp4")[0], 404)
        self.assertEqual(self.ask("/state", Host="evil.example:80")[0], 403)
        self.assertEqual(self.ask("/bye", "POST", Host="evil.example")[0], 403)
        self.assertFalse(self.window.seen.is_set())

    def test_bye_ends_it(self):
        self.assertEqual(self.ask("/bye", "POST")[0], 204)
        self.assertTrue(self.window.seen.wait(1))


class Runs(unittest.TestCase):
    def film(self, answers):
        """The real yt-dlp against a small server of this PC. answers: address -> (code, kind, bytes), without a length."""
        import http.server, tempfile, threading
        from unittest import mock
        try:
            import yt_dlp  # noqa: F401
        except ImportError:
            self.skipTest("yt-dlp is not here")

        class Site(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                code, kind, body = answers.get(self.path, (404, "text/plain", b""))
                self.send_response(code)
                self.send_header("Content-Type", kind)
                self.end_headers()
                self.wfile.write(body)
            do_HEAD = do_GET
        site = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
        threading.Thread(target=site.serve_forever, daemon=True).start()
        self.addCleanup(site.server_close)
        self.addCleanup(site.shutdown)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        with mock.patch.object(drop, "say", lambda text: None):
            return drop.download("http://127.0.0.1:%d/%s" % (site.server_address[1], next(iter(answers))[1:]), folder.name)

    LIST = "#EXTM3U\n#EXT-X-TARGETDURATION:4\n" + "".join("#EXTINF:4,\n%d.ts\n" % n for n in range(4)) + "#EXT-X-ENDLIST\n"

    def test_the_site_does_not_choose_where_its_file_goes(self):
        for kind, name in (("video/x\\..\\planted.py", "video0.x"), ("video/\\..\\planted.py", "video0.mp4"), ("video/x-new", "video0.x"), ("video/webm", "video0.webm")):
            files, _ = self.film({"/film": (200, kind, b"film" * 50)})
            self.assertEqual(Path(files[0]).name, name)

    def test_a_live_broadcast_is_refused(self):
        try:
            import yt_dlp
        except ImportError:
            self.skipTest("yt-dlp is not here")
        for live in ({"is_live": True}, {"live_status": "is_live"}):
            with yt_dlp.YoutubeDL(drop.ydl_options(".", lambda state: None)) as ydl, self.assertRaises(drop.Stop) as stop:
                ydl.process_ie_result({"id": "1", "title": "t", "extractor": "x", "url": "https://a.test/v.mp4", "ext": "mp4", **live})
            self.assertIn("live", str(stop.exception))

    def tool(self, digest=None):
        import hashlib, io, json, zipfile
        packed = io.BytesIO()
        with zipfile.ZipFile(packed, "w") as wheel:
            wheel.writestr("yt_dlp_fake/__init__.py", "here = True")
        data = packed.getvalue()
        about = {"info": {"version": "2"}, "urls": [
            {"filename": "yt_dlp-2.tar.gz", "url": "no", "digests": {"sha256": ""}},
            {"filename": "yt_dlp-2-py3-none-any.whl", "url": "https://x.test/w", "digests": {"sha256": digest or hashlib.sha256(data).hexdigest()}}]}
        return data, lambda link: (link, json.dumps(about))

    def test_the_tool_is_fetched_checked_and_found(self):
        import io, os, tempfile
        from unittest import mock
        with tempfile.TemporaryDirectory() as tools, mock.patch.object(drop, "TOOLS", tools), mock.patch.object(sys, "path", list(sys.path)):
            os.makedirs(os.path.join(tools, "1", "old"))
            data, about = self.tool()
            with mock.patch.object(drop, "fetch", about), mock.patch.object(drop.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(data)):
                drop.newest_tool()
            self.assertEqual(os.listdir(tools), ["2"])
            drop.use_tool()
            import yt_dlp_fake
            self.assertTrue(yt_dlp_fake.here)

    def test_a_damaged_tool_is_refused_and_the_old_one_stays(self):
        import io, os, tempfile
        from unittest import mock
        with tempfile.TemporaryDirectory() as tools, mock.patch.object(drop, "TOOLS", tools):
            os.makedirs(os.path.join(tools, "1"))
            data, about = self.tool(digest="0" * 64)
            with mock.patch.object(drop, "fetch", about), mock.patch.object(drop.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(data)):
                self.assertRaises(ValueError, drop.newest_tool)
            self.assertEqual(os.listdir(tools), ["1"])

    def test_two_runs_never_share_a_folder_and_old_ones_go(self):
        import os, tempfile, time
        from unittest import mock
        with tempfile.TemporaryDirectory() as work, mock.patch.object(drop, "WORK", work):
            first, second = drop.own_folder(), drop.own_folder()
            self.assertNotEqual(first, second)
            os.utime(first, (time.time() - 4 * 3600,) * 2)
            drop.own_folder()
            self.assertFalse(os.path.exists(first))
            self.assertTrue(os.path.exists(second))


class Words(unittest.TestCase):
    def test_plain_reasons(self):
        self.assertIn("signed-in", drop.explain("ERROR: Account authentication is required. Use --cookies"))
        self.assertIn("copy-protected", drop.explain("This video is DRM protected"))

    def test_names(self):
        self.assertEqual(drop.safe_name("a/b: c?"), "a b c.mp4")
        self.assertEqual(drop.safe_name("///"), "Video.mp4")


if __name__ == "__main__":
    unittest.main()
