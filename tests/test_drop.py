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
        for bad in ("hello", "", "http://192.168.1.1/x", "http://localhost/x", "https://nas.local/v", "file:///etc/passwd"):
            with self.assertRaises(drop.Stop):
                drop.find_link(bad)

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
        return {"video": "h264", "audio": "aac", "tag": "avc1", "pictures": 1, "width": 1920, "height": 1080, "pixels": "yuv420p", "seconds": 5, **more}

    def test_leaves_a_good_file_alone(self):
        self.assertIsNone(drop.plan(self.seen(), {"libx264"}))
        self.assertIsNone(drop.plan(self.seen(audio=None), {"libx264"}))

    def test_wrong_hevc_tag_is_only_relabelled(self):
        self.assertEqual(drop.plan(self.seen(video="hevc", tag="hev1"), set())[0][:4], ["-c:v", "copy", "-tag:v", "hvc1"])

    def test_second_picture_is_dropped_without_a_conversion(self):
        self.assertEqual(drop.plan(self.seen(pictures=2), set())[0], ["-c:v", "copy", "-c:a", "copy"])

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


class Words(unittest.TestCase):
    def test_plain_reasons(self):
        self.assertIn("signed-in", drop.explain("ERROR: Account authentication is required. Use --cookies"))
        self.assertIn("copy-protected", drop.explain("This video is DRM protected"))

    def test_names(self):
        self.assertEqual(drop.safe_name("a/b: c?"), "a b c.mp4")
        self.assertEqual(drop.safe_name("///"), "Video.mp4")


if __name__ == "__main__":
    unittest.main()
