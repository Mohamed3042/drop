#!/usr/bin/env python3
"""Drop: one public video link in, one video in the iPhone's Photos.

Runs inside the free app a-Shell on the phone itself, with yt-dlp and a-Shell's
own ffmpeg. No server, no account, no cookies. While it works, a-Shell's built-in
browser shows index.html from this folder, fed by a small window on 127.0.0.1.
Off a phone it writes to ./saved instead of Photos, so everything except the last
step can be tested anywhere (DROP_WINDOW=1 opens the window there too).

    python3 drop.py "<link, or shared text with a link in it>"

The bridge to Photos follows UMDL (MIT, github.com/TheKfcBandit/UMDL).
"""
import base64
import hashlib
import html
import importlib
import io
import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOME = os.path.expanduser("~")
IOS = sys.platform == "ios" or "/Containers/Data/Application/" in HOME or HOME.startswith("/var/mobile")
WORK = os.path.join(HOME, "Documents", "drop") if IOS else os.path.abspath("saved")
STAMP, TOOLS = os.path.join(WORK, "tools.stamp"), os.path.join(WORK, "tools")
SAFARI = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_5 like Mac OS X) AppleWebKit/605.1.15 "
          "(KHTML, like Gecko) Version/18.5 Mobile/15E148 Safari/604.1")
PHOTOS_PIXELS = {"h264": ("yuv420p", "yuvj420p"), "hevc": ("yuv420p", "yuvj420p", "yuv420p10le")}
PHOTOS_AUDIO = {None, "aac", "alac", "ac3", "eac3"}


class Stop(Exception):
    """Ends the run with one plain sentence for the owner."""


def say(text):
    print(text, flush=True)


# ---------------------------------------------------------------- the window

class Window:
    """What the page shows. It answers this phone only, and only while a video is on its way."""

    def __init__(self):
        self.state = {"step": "tools", "p": 0.0, "title": "", "size": "", "why": "", "poster": False, "video": False}
        self.files, self.seen, self.server = {}, threading.Event(), None

    def tell(self, step=None, p=None, **more):
        if step:
            more["step"] = step
        if p is not None:  # never backwards: sound is fetched after the picture
            more["p"] = max(self.state["p"], round(min(p, 1.0), 3))
        self.state = {**self.state, **more}

    def poster(self, address):
        def work():
            try:
                request = urllib.request.Request(address, headers={"User-Agent": SAFARI})
                with urllib.request.urlopen(request, timeout=10) as answer:
                    self.files["/poster.jpg"] = answer.read(6_000_000)
                self.tell(poster=True)
            except Exception:  # a missing preview must never stop a download
                pass
        if str(address).startswith("https://"):
            threading.Thread(target=work, daemon=True).start()

    def open(self, page):
        if not os.path.exists(page):
            return
        with open(page, "rb") as source:
            self.files["/"] = source.read()
        window = self

        class Answer(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def here(self):  # a foreign page must not reach in through another name
                return (self.headers.get("Host") or "").rsplit(":", 1)[0] in ("localhost", "127.0.0.1")

            def give(self, code, kind, body, **more):
                self.send_response(code)
                for name, value in {"Content-Type": kind, "Content-Length": str(len(body)), "Cache-Control": "no-store", **more}.items():
                    self.send_header(name.replace("_", "-"), value)
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                path = self.path.split("?")[0]
                if not self.here():
                    return self.give(403, "text/plain", b"")
                if path == "/state":
                    return self.give(200, "application/json", json.dumps(window.state).encode())
                if path == "/video.mp4" and window.files.get(path):
                    return self.video(window.files[path])
                if path in ("/", "/poster.jpg") and window.files.get(path):
                    return self.give(200, "text/html; charset=utf-8" if path == "/" else "image/jpeg", window.files[path])
                self.give(404, "text/plain", b"")

            def video(self, path):
                size = os.path.getsize(path)
                part = re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers.get("Range") or "")
                first = int(part[1]) if part else 0
                last = min(int(part[2]), size - 1) if part and part[2] else size - 1
                if first > last:
                    return self.give(416, "text/plain", b"", Content_Range="bytes */%d" % size)
                self.send_response(206 if part else 200)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(last - first + 1))
                if part:
                    self.send_header("Content-Range", "bytes %d-%d/%d" % (first, last, size))
                self.end_headers()
                with open(path, "rb") as source:
                    source.seek(first)
                    left = last - first + 1
                    while left > 0:
                        piece = source.read(min(left, 1 << 18))
                        if not piece:
                            break
                        self.wfile.write(piece)
                        left -= len(piece)

            def do_POST(self):
                self.give(204 if self.here() else 403, "text/plain", b"")
                if self.here() and self.path == "/bye":
                    window.seen.set()

        class Quiet(ThreadingHTTPServer):
            daemon_threads = True

            def handle_error(self, *_):  # the page may leave in the middle of an answer
                pass

        self.server = Quiet(("127.0.0.1", 0), Answer)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        address = "http://localhost:%d/" % self.server.server_address[1]
        if IOS:
            subprocess.run(["internalbrowser", address])
        else:
            say("Window: " + address)

    def close(self, wait):
        """The page takes the video into its own memory and says bye; then nothing is left running."""
        if self.server:
            self.seen.wait(wait)
            self.server.shutdown()
            self.server.server_close()


window = Window()


# ---------------------------------------------------------------- the link

def find_link(text):
    """The first web link in whatever the share sheet or the clipboard handed over.
    The Shortcut sends it as b64:..., so shared text can never become a command."""
    if (text or "").startswith("b64:"):
        try:
            text = base64.b64decode(re.sub(r"\s", "", text[4:])).decode("utf-8", "replace")
        except ValueError:
            text = ""
    found = re.search(r"https?://[^\s<>\"']+", text or "", re.I)
    if not found:
        raise Stop("No link came with that. Share a video to Drop, or copy its link first.")
    link = found[0].rstrip(").,;!?]")
    try:
        host = (urllib.parse.urlsplit(link).hostname or "").rstrip(".")
    except ValueError:
        host = ""
    if "." not in host or ":" in host or is_number(host) or host.endswith((".local", ".internal", ".localhost")):
        raise Stop("That is not a public web address.")
    return link


def is_number(host):
    """127.0.0.1, and its other spellings such as 0x7f.1"""
    try:
        socket.inet_aton(host)
        return True
    except OSError:
        return False


def is_reddit(link):
    host = (urllib.parse.urlsplit(link).hostname or "").lower()
    return host == "redd.it" or host == "reddit.com" or host.endswith(".reddit.com")


def fetch(link):
    request = urllib.request.Request(link, headers={"User-Agent": SAFARI})
    with urllib.request.urlopen(request, timeout=20) as answer:
        return answer.geturl(), answer.read(3_000_000).decode("utf-8", "replace")


def reddit_stream(link, get=fetch):
    """Reddit shows any public post on its own embed page; the video's list of
    qualities is linked there. Returns (stream address, title)."""
    path = urllib.parse.urlsplit(link).path
    if "/comments/" not in path:  # redd.it/abc and the app's /s/ links lead to the post
        path = urllib.parse.urlsplit(get(link)[0]).path
    if "/comments/" not in path:
        raise Stop("Reddit did not say which post that is.")
    page = html.unescape(get("https://embed.reddit.com" + path.rstrip("/") + "/")[1])
    video = re.search(r"v\.redd\.it/((?!link\b)[a-z0-9]{8,})", page)
    if not video:
        raise Stop("Reddit shows no video of its own in that post.")
    words = path.split("/comments/")[1].split("/")[1:2]  # the address carries the title
    title = urllib.parse.unquote(words[0] if words else "").replace("_", " ").strip().capitalize()
    return "https://v.redd.it/%s/DASHPlaylist.mpd" % video[1], title or "Reddit video"


# ---------------------------------------------------------------- download

def no_live(info, *, incomplete=False):
    """A broadcast has no end: it would run until the phone is full."""
    if info.get("is_live") or info.get("live_status") == "is_live":
        raise Stop("That is still live. Try again when it is over.")


def ydl_options(folder, hook, tiktok=False):
    return {
        # TikTok's sharpest file can come without sound, and its separate sound is only the
        # song, not what is said: take the sound from its next best complete file instead.
        "format": "b[height>=1080][width>=1080]/bv+b/b" if tiktok else "bv*+ba/b",
        "allow_multiple_video_streams": tiktok,
        # 1080p on the short side first, then what Photos plays without a conversion.
        "format_sort": ["res:1080", "vcodec:h264", "acodec:aac", "proto:https"],
        "outtmpl": os.path.join(folder, "video.%(ext)s"),
        "noplaylist": True, "playlist_items": "1", "quiet": True, "no_warnings": True, "noprogress": True,
        "retries": 5, "fragment_retries": 5, "concurrent_fragment_downloads": 4,
        "match_filter": no_live, "progress_hooks": [hook], "updatetime": False, "cachedir": False,
    }


def newest_tool():
    """yt-dlp straight from its publisher, checked against the published checksum. a-Shell's
    pip can put it where a Python that is already running does not look."""
    about = json.loads(fetch("https://pypi.org/pypi/yt-dlp/json")[1])
    version = about["info"]["version"]
    home = os.path.join(TOOLS, version)
    if not os.path.isdir(home):
        wheel = next(file for file in about["urls"] if file["filename"].endswith("-py3-none-any.whl"))
        with urllib.request.urlopen(wheel["url"], timeout=60) as answer:
            data = answer.read()
        if hashlib.sha256(data).hexdigest() != wheel["digests"]["sha256"]:
            raise ValueError("it arrived damaged")
        shutil.rmtree(home + ".new", ignore_errors=True)
        with zipfile.ZipFile(io.BytesIO(data)) as packed:
            packed.extractall(home + ".new")
        os.replace(home + ".new", home)
    for name in os.listdir(TOOLS):
        if name != version:
            shutil.rmtree(os.path.join(TOOLS, name), ignore_errors=True)


def fresh_tools():
    """Sites change every few weeks, so yt-dlp is renewed when it is three days old."""
    if not IOS:
        return
    trouble = ""
    if not (os.path.exists(STAMP) and time.time() - os.path.getmtime(STAMP) < 3 * 86400):
        say("Getting the newest tools")
        try:
            newest_tool()
            open(STAMP, "w").close()
        except Exception as error:  # the copy from last time may still do
            trouble = "%s: %s" % (type(error).__name__, error)
            say(trouble)
    use_tool()
    try:
        import yt_dlp  # noqa: F401
    except ImportError as error:
        raise Stop("The download tool did not arrive. " + (trouble or str(error))[:160]) from error


def use_tool():
    for name in sorted(os.listdir(TOOLS) if os.path.isdir(TOOLS) else []):
        if not name.endswith(".new"):
            sys.path.insert(0, os.path.join(TOOLS, name))
    importlib.invalidate_caches()


def download(link, folder):
    import yt_dlp
    title, host = None, urllib.parse.urlsplit(link).hostname or ""
    if is_reddit(link):
        link, title = reddit_stream(link)
    shown, parts, files = [-10], [], []

    def hook(state):
        total = state.get("total_bytes") or state.get("total_bytes_estimate")
        part = int(100 * state.get("downloaded_bytes", 0) / total) if total else 0
        if state.get("filename") not in parts:
            parts.append(state.get("filename"))
            if len(parts) == 1:
                about = state.get("info_dict") or {}
                sides = [side for side in (about.get("width"), about.get("height")) if side]
                window.tell(title=title or about.get("title") or "", size="%dp" % min(sides) if len(sides) == 2 else "")
                window.poster(about.get("thumbnail") or "")
        # The picture is most of the way, the sound the rest.
        window.tell("catch", 0.06 + part * (0.0074 if len(parts) == 1 else 0) + (0.74 + part * 0.0008 if len(parts) > 1 else 0))
        if state.get("status") == "downloading" and abs(part - shown[0]) >= 10:
            shown[0] = part
            say("  %d %%" % part)

    try:
        with yt_dlp.YoutubeDL(ydl_options(folder, hook, host.endswith("tiktok.com"))) as ydl:
            info = ydl.extract_info(link, download=False)
            if info and info.get("entries") is not None:
                info = next((entry for entry in info["entries"] if entry), None)
            if not info:
                raise Stop("No video came back from that page.")
            no_live(info)
            # Picture and sound stay two files here and fit() joins them: yt-dlp's own joining
            # failed on the phone and kept the reason to itself.
            for at, part in enumerate(info.get("requested_formats") or [info]):
                whole = {**info, **part}
                whole.pop("requested_formats", None)
                kind = re.match(r"\w{0,20}", whole.get("ext") or "")[0]  # the site's own word: as a path it leads out of the folder
                files.append(os.path.join(folder, "video%d.%s" % (at, kind or "mp4")))
                if not ydl.dl(files[-1], whole)[0] or not os.path.exists(files[-1]):
                    raise Stop("The video stopped coming halfway. Try again.")
    except (yt_dlp.utils.YoutubeDLError, OSError) as error:
        if os.path.exists(STAMP):  # the site may have changed: the next try starts with new tools
            os.remove(STAMP)
        raise Stop(explain(str(error))) from error
    return files, title or info.get("title") or "Video"


def explain(error):
    low = error.lower()
    if "drm" in low:
        return "This video is copy-protected."
    if any(word in low for word in ("log in", "login", "sign in", "cookies", "authentication", "private")):
        return "This site shows that video only to signed-in people."
    if "unsupported url" in low or "no video" in low:
        return "There is no video on that page."
    return "The site did not hand it over: " + re.sub(r"\s+", " ", re.sub(r"\x1b\[[0-9;]*m", "", error))[:200]


# ---------------------------------------------------------------- what Photos can play

def run(command):
    if IOS:  # a-Shell starts a program from one line of text, not from a list
        command = shlex.join(command)
    done = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return done.returncode, done.stdout.decode("utf-8", "replace"), done.stderr.decode("utf-8", "replace")


def look(path, need="video"):
    code, out, _ = run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", path])
    try:
        data = json.loads(out)
    except ValueError:
        data = {}
    seen = {"video": None, "audio": None, "tag": "", "pictures": 0, "width": 0, "height": 0, "pixels": "",
            "box": (data.get("format") or {}).get("format_name") or "",
            "seconds": float((data.get("format") or {}).get("duration") or 0)}
    for stream in data.get("streams") or []:
        kind = stream.get("codec_type")
        seen["pictures"] += kind == "video"
        if kind in ("video", "audio") and seen[kind] is None and not (stream.get("disposition") or {}).get("attached_pic"):
            seen[kind] = stream.get("codec_name")
            if kind == "video":
                seen.update(tag=stream.get("codec_tag_string") or "", width=stream.get("width") or 0,
                            height=stream.get("height") or 0, pixels=stream.get("pix_fmt") or "")
    if code or not seen[need]:
        raise Stop("The file that came back holds no %s." % ("sound" if need == "audio" else "picture"))
    return seen


def plan(seen, encoders):
    """ffmpeg's settings to make the file fit for Photos: None when it already is,
    else a list of attempts, best first."""
    audio = ["-c:a", "copy"] if seen["audio"] in PHOTOS_AUDIO else ["-c:a", "aac", "-b:a", "256k"]
    copies = []
    if seen["pixels"] in PHOTOS_PIXELS.get(seen["video"], ()):
        tag_wrong = seen["video"] == "hevc" and seen["tag"] != "hvc1"
        if audio[1] == "copy" and not tag_wrong and seen["pictures"] < 2 and "mp4" in seen["box"].split(","):
            return None
        copies = [["-c:v", "copy"] + (["-tag:v", "hvc1"] if seen["video"] == "hevc" else []) + audio]
    rate = str(max(4, round(seen["width"] * seen["height"] * 5 / 1e6))) + "M"  # about 10 Mbit/s at 1080p
    attempts = [(name, ["-c:v", name] + rest + ["-pix_fmt", "yuv420p"] + audio) for name, rest in (
        ("hevc_videotoolbox", ["-b:v", rate, "-tag:v", "hvc1"]),
        ("h264_videotoolbox", ["-b:v", rate]),
        ("libx264", ["-crf", "18", "-preset", "veryfast"]),
    )]
    return copies + [args for name, args in attempts if name in encoders]


def fit(path, sound=None):
    seen = look(path)
    if sound:
        heard = look(sound, "audio")
        seen.update(audio=heard["audio"], pictures=2, seconds=max(seen["seconds"], heard["seconds"]))  # two files are never fit as they are
    encoders = set(re.findall(r"\b(?:hevc_videotoolbox|h264_videotoolbox|libx264)\b", run(["ffmpeg", "-hide_banner", "-encoders"])[1]))
    attempts = plan(seen, encoders)
    if attempts is None:
        return path, seen
    say("Making it fit for Photos")
    window.tell("fit", 0.9)
    target, trouble = os.path.splitext(path)[0] + "_photos.mp4", ""
    source = ["-i", path] + (["-i", sound, "-map", "0:v:0", "-map", "1:a:0"] if sound else ["-map", "0:v:0", "-map", "0:a:0?"])
    for args in attempts:
        code, _, words = run(["ffmpeg", "-y", "-v", "error"] + source + args + [target])
        if code == 0 and os.path.exists(target) and os.path.getsize(target) > 10_000:
            made = look(target)
            whole = not seen["seconds"] or abs(made["seconds"] - seen["seconds"]) < 1.5  # some files do not say how long they are
            if whole and bool(made["audio"]) == bool(seen["audio"]):
                return target, made
            words = "it came out as %.0f of %.0f s, sound: %s" % (made["seconds"], seen["seconds"], made["audio"])
        lines = [line for line in words.strip().splitlines() if line.strip()] or ["code %s" % code]
        trouble = lines[0]
        say("%s: %s" % (args[1], "\n  ".join(lines[:4])))
        if os.path.exists(target):
            os.remove(target)
    free = shutil.disk_usage(os.path.dirname(path)).free / 1e6
    say("%d MB free" % free)
    if free < 300:
        raise Stop("The phone is nearly full: %d MB left. Make some room, then try again." % free)
    raise Stop("Photos could not be given this video. " + trouble[-160:])


# ---------------------------------------------------------------- Photos

class Photos:
    """PhotoKit through ctypes: a-Shell may add to the library, so no file has to
    travel through Shortcuts, whose hand-over breaks on big files (a-Shell #1138)."""

    def __init__(self):
        import ctypes
        self.c = c = ctypes
        self.objc = c.CDLL("/usr/lib/libobjc.A.dylib")
        c.CDLL("/System/Library/Frameworks/Photos.framework/Photos")
        for name in ("objc_getClass", "sel_registerName"):
            getattr(self.objc, name).restype = c.c_void_p
            getattr(self.objc, name).argtypes = [c.c_char_p]
        self.objc.objc_autoreleasePoolPush.restype = c.c_void_p
        self.objc.objc_autoreleasePoolPop.argtypes = [c.c_void_p]
        self.keep = []

    def cls(self, name):
        found = self.objc.objc_getClass(name.encode())
        if not found:
            raise Stop("Photos could not be reached on this iOS version.")
        return found

    def send(self, target, selector, *args, returns="object", types=()):
        c = self.c
        kind = c.c_void_p if returns == "object" else returns
        call = c.CFUNCTYPE(kind, c.c_void_p, c.c_void_p, *types)(("objc_msgSend", self.objc))
        return call(target, self.objc.sel_registerName(selector.encode()), *args)

    def text(self, value):
        return self.send(self.cls("NSString"), "stringWithUTF8String:", value.encode("utf-8"), types=(self.c.c_char_p,))

    def block(self, function, *types):
        c = self.c

        class Descriptor(c.Structure):
            _fields_ = [("reserved", c.c_ulong), ("size", c.c_ulong)]

        class Literal(c.Structure):
            _fields_ = [("isa", c.c_void_p), ("flags", c.c_int), ("reserved", c.c_int),
                        ("invoke", c.c_void_p), ("descriptor", c.c_void_p)]

        invoke = c.CFUNCTYPE(None, c.c_void_p, *types)(function)
        descriptor = Descriptor(0, c.sizeof(Literal))
        isa = c.addressof(c.c_void_p.in_dll(c.CDLL(None), "_NSConcreteGlobalBlock"))
        literal = Literal(isa, 1 << 28, 0, c.cast(invoke, c.c_void_p).value, c.addressof(descriptor))
        self.keep += [invoke, descriptor, literal]
        return c.addressof(literal)

    def allowed(self):
        c, library = self.c, self.cls("PHPhotoLibrary")

        def state():
            return self.send(library, "authorizationStatusForAccessLevel:", 1, returns=c.c_long, types=(c.c_long,))

        if state() == 0:  # never asked: iOS shows its own question once
            answered = threading.Event()
            self.send(library, "requestAuthorizationForAccessLevel:handler:", 1,
                      self.block(lambda _block, _state: answered.set(), c.c_long),
                      returns=None, types=(c.c_long, c.c_void_p))
            answered.wait(120)
        return state() in (3, 4)

    def add(self, path, name):
        c = self.c
        if not self.allowed():
            raise Stop("a-Shell may not add to Photos yet: Settings, Apps, a-Shell, Photos, Add Photos Only.")
        pool = self.objc.objc_autoreleasePoolPush()
        try:
            link = self.send(self.cls("NSURL"), "fileURLWithPath:", self.text(path), types=(c.c_void_p,))
            original, now, trouble = self.text(name), self.send(self.cls("NSDate"), "date"), []

            def changes(_block):
                try:
                    request = self.send(self.cls("PHAssetCreationRequest"), "creationRequestForAsset")
                    options = self.send(self.send(self.cls("PHAssetResourceCreationOptions"), "alloc"), "init")
                    self.send(options, "setOriginalFilename:", original, returns=None, types=(c.c_void_p,))
                    self.send(request, "addResourceWithType:fileURL:options:", 2, link, options,
                              returns=None, types=(c.c_long, c.c_void_p, c.c_void_p))
                    self.send(request, "setCreationDate:", now, returns=None, types=(c.c_void_p,))
                except Exception as error:  # nothing may escape into the system's thread
                    trouble.append(str(error))

            error = c.c_void_p()
            done = self.send(self.send(self.cls("PHPhotoLibrary"), "sharedPhotoLibrary"),
                             "performChangesAndWait:error:", self.block(changes), c.byref(error),
                             returns=c.c_bool, types=(c.c_void_p, c.c_void_p))
            if trouble or not done:
                raise Stop("Photos refused the file. " + (trouble[0] if trouble else ""))
        finally:
            self.objc.objc_autoreleasePoolPop(pool)


def first_picture(path):
    """Some sites send no preview (Reddit): take one from the video itself."""
    if window.server and not window.state["poster"]:
        target = path + ".jpg"
        for at in ("1", "0"):  # a clip can be shorter than a second
            run(["ffmpeg", "-y", "-v", "error", "-ss", at, "-i", path, "-frames:v", "1",
                 "-vf", "scale=720:-2", "-pix_fmt", "yuvj420p", target])
            if os.path.exists(target) and os.path.getsize(target):
                with open(target, "rb") as picture:
                    window.files["/poster.jpg"] = picture.read()
                window.tell(poster=True)
                return


def safe_name(title):
    plain = re.sub(r"\s+", " ", re.sub(r"[^\w\s.,'()-]+", " ", title))
    return (plain.strip()[:80].strip(" .") or "Video") + ".mp4"


def keep(path, title):
    if IOS:
        Photos().add(path, safe_name(title))
        return "In your Photos"
    target = os.path.join(WORK, safe_name(title))
    shutil.copyfile(path, target)
    return target


# ---------------------------------------------------------------- one run

def own_folder():
    """Each run has its own, so a second one cannot take away the first one's video.
    What a stopped run left behind goes after three hours."""
    os.makedirs(WORK, exist_ok=True)
    for name in os.listdir(WORK):
        old = os.path.join(WORK, name)
        if name.startswith("run-") and time.time() - os.path.getmtime(old) > 3 * 3600:
            shutil.rmtree(old, ignore_errors=True)
    return tempfile.mkdtemp(prefix="run-", dir=WORK)


def main(argv):
    started = time.time()
    folder, good = None, False
    try:
        link = find_link(argv[1] if len(argv) > 1 else "")
        folder = own_folder()
        if IOS or os.environ.get("DROP_WINDOW"):
            try:
                window.open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.html"))
            except Exception as error:  # the text below says the same things
                say("No window: %s" % error)
        fresh_tools()
        say("Catching it")
        window.tell("catch", 0.04)
        files, title = download(link, folder)
        first_picture(files[0])
        path, seen = fit(*files[:2])
        size = "%dp" % min(seen["width"], seen["height"])
        window.tell("save", 0.96, title=title, size=size)
        where = keep(path, title)
        window.files["/video.mp4"] = path
        window.tell("done", 1, video=True)
        good = True
        say("%s: %s, %s, %.1f s" % (where, title[:60], size, time.time() - started))
        window.close(25)
    except Stop as stop:
        say(str(stop))
        window.tell("fail", why=str(stop))
        window.close(8)
    except Exception as error:
        say("Something broke: %s: %s" % (type(error).__name__, error))
        window.tell("fail", why="Something broke. Try the link again.")
        window.close(8)
    finally:
        if folder:
            shutil.rmtree(folder, ignore_errors=True)
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
