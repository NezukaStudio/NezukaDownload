#!/usr/bin/env python3
import os
import re
import shutil
import sys
import termios
import threading
import time
import tty
import unicodedata

import requests
import yt_dlp

VERSION = "3.8"
TIKWM = "https://www.tikwm.com/api/"
UA = {"User-Agent": "Mozilla/5.0 (Linux; Android 10) AppleWebKit/537.36"}
SQUARE_CROP = "crop='min(iw,ih)':'min(iw,ih)'"
MB = 1048576

RESET = "\033[0m"
BOLD = "\033[1m"
DIM = "\033[90m"
GRADIENT = [39, 45, 51, 50, 49, 48, 47, 46]

STAGES = {
    "info": ("Fetching media info...", "Media info loaded"),
    "thumb": ("Downloading thumbnail...", "Thumbnail downloaded"),
    "tconv": ("Converting & cropping cover art (1:1)...", "Cover art converted & cropped"),
    "audio": ("Converting audio to MP3...", "Audio converted to MP3"),
    "meta": ("Writing metadata...", "Metadata written"),
    "embed": ("Embedding cover art into MP3...", "Cover art embedded into MP3!"),
    "merge": ("Merging video and audio...", "Video and audio merged"),
}
PP_KEYS = {
    "FFmpegThumbnailsConvertor": "tconv",
    "FFmpegExtractAudio": "audio",
    "FFmpegMetadata": "meta",
    "EmbedThumbnail": "embed",
    "FFmpegMerger": "merge",
    "Merger": "merge",
}
TAG_KEYS = [
    ("[ThumbnailsConvertor]", "tconv"),
    ("[EmbedThumbnail]", "embed"),
    ("[ExtractAudio]", "audio"),
    ("[Metadata]", "meta"),
    ("[Merger]", "merge"),
]


def W():
    return max(30, shutil.get_terminal_size((50, 24)).columns)


def c256(n):
    return f"\033[38;5;{n}m"


def hide_cursor():
    sys.stdout.write("\033[?25l")
    sys.stdout.flush()


def show_cursor():
    sys.stdout.write("\033[?25h")
    sys.stdout.flush()


def clear_screen():
    sys.stdout.write("\033[2J\033[3J\033[H")
    sys.stdout.flush()


def dwidth(s):
    w = 0
    for ch in s:
        if unicodedata.combining(ch):
            continue
        w += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
    return w


def fit(s, width):
    s = str(s)
    if width < 2:
        return ""
    if dwidth(s) <= width:
        return s
    out, w = "", 0
    for ch in s:
        cw = dwidth(ch)
        if w + cw > width - 1:
            break
        out += ch
        w += cw
    return out + "…"


def short_path(p):
    p = p.replace("/storage/emulated/0", "/sdcard")
    limit = W() - 12
    if dwidth(p) <= limit:
        return p
    return "…" + p[-(limit - 1):]


def center(s, width):
    left = (width - dwidth(s)) // 2
    return " " * left + s + " " * (width - dwidth(s) - left)


def rule():
    print(f"{DIM}{'─' * (W() - 1)}{RESET}")


def info(m): print(f"\033[1;34m[*]{RESET} {fit(m, W() - 5)}")
def ok(m): print(f"\033[1;32m[✓]{RESET} {fit(m, W() - 5)}")
def warn(m): print(f"\033[1;33m[!]{RESET} {fit(m, W() - 5)}")
def err(m): print(f"\033[1;31m[✗]{RESET} {m}", file=sys.stderr)
def num(x): return f"{int(x or 0):,}"


def ask(prompt):
    sys.stdout.write(f" {c256(51)}❯{RESET} {BOLD}{prompt}{RESET} ")
    sys.stdout.flush()
    return input().strip()


class Spinner:
    FRAMES = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"

    def __init__(self, text):
        self.text = text
        self._stop = threading.Event()
        self._thread = None

    def _run(self):
        i = 0
        while not self._stop.is_set():
            color = c256(GRADIENT[i % len(GRADIENT)])
            frame = self.FRAMES[i % len(self.FRAMES)]
            txt = fit(self.text, W() - 6)
            sys.stdout.write(f"\r\033[K {color}{frame}{RESET} {txt}")
            sys.stdout.flush()
            i += 1
            time.sleep(0.08)

    def start(self):
        hide_cursor()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return self

    def stop(self, final=None, success=True):
        self._stop.set()
        if self._thread:
            self._thread.join()
        sys.stdout.write("\r\033[K")
        sys.stdout.flush()
        show_cursor()
        if final:
            (ok if success else warn)(final)


class Stages:
    def __init__(self):
        self.key = None
        self.spin = None
        self.done = None

    def begin(self, key, text, done):
        if self.key == key:
            return
        self.finish()
        self.key = key
        self.done = done
        self.spin = Spinner(text).start()

    def finish(self):
        if self.spin:
            self.spin.stop(self.done)
        self.spin = None
        self.key = None

    def abort(self):
        if self.spin:
            self.spin.stop()
        self.spin = None
        self.key = None


class StageLogger:
    def __init__(self, stages):
        self.stages = stages

    def debug(self, msg):
        msg = str(msg)
        for tag, key in TAG_KEYS:
            if msg.startswith(tag):
                self.stages.begin(key, *STAGES[key])
                return
        low = msg.lower()
        if msg.startswith("[info]") and "thumbnail" in low and ("downloading" in low or "writing" in low):
            self.stages.begin("thumb", *STAGES["thumb"])

    def info(self, msg):
        self.debug(msg)

    def warning(self, msg):
        pass

    def error(self, msg):
        pass


def banner(animate=True):
    width = max(26, min(W() - 2, 46))
    inner = width - 2
    title = fit("MEDIA DOWNLOADER", inner - 2)
    sub = fit(f"v{VERSION}", inner - 2)
    tag = fit("YouTube · TikTok · MP3 / MP4", inner - 2)

    def border(l, r):
        return f"{c256(39)}{l}{'─' * inner}{r}{RESET}"

    def plain_row(text, color):
        return f"{c256(39)}│{RESET}{color}{center(text, inner)}{RESET}{c256(39)}│{RESET}"

    def title_row(hl):
        padded = center(title, inner)
        out = f"{c256(39)}│{RESET}"
        for i, ch in enumerate(padded):
            if abs(i - hl) <= 1:
                out += f"\033[1;97m{ch}"
            else:
                out += f"{BOLD}{c256(51)}{ch}"
        return out + f"{RESET}{c256(39)}│{RESET}"

    print()
    rows = [
        border("╭", "╮"),
        title_row(-10),
        plain_row(sub, c256(46)),
        plain_row(tag, DIM),
        border("╰", "╯"),
    ]
    hide_cursor()
    for r in rows:
        print(" " + r)
        sys.stdout.flush()
        if animate:
            time.sleep(0.07)

    if animate:
        for hl in range(-2, inner + 3, 2):
            sys.stdout.write(f"\033[4A\r {title_row(hl)}\033[4B\r")
            sys.stdout.flush()
            time.sleep(0.02)
        sys.stdout.write(f"\033[4A\r {title_row(-10)}\033[4B\r")
    show_cursor()
    print()


def boot(folder):
    def check_ffmpeg():
        return bool(shutil.which("ffmpeg"))

    def check_storage():
        return os.access(folder, os.W_OK)

    def check_network():
        try:
            requests.head("https://www.google.com", headers=UA, timeout=3)
            return True
        except Exception:
            return False

    steps = [
        ("Checking ffmpeg...", check_ffmpeg, "ffmpeg ready", "ffmpeg missing (pkg install ffmpeg)"),
        ("Checking storage...", check_storage, f"Saving to {short_path(folder)}", "Storage not writable"),
        ("Checking network...", check_network, "Network online", "Offline, check your connection"),
    ]
    for text, fn, good, bad in steps:
        sp = Spinner(text).start()
        time.sleep(0.4)
        res = fn()
        sp.stop(good if res else bad, success=res)
    print()
    rule()


def fmt_time(s):
    s = int(s)
    return f"{s // 60:02d}:{s % 60:02d}"


def render_bar(done, total, label="File", speed=None, eta=None):
    cols = W()
    spin = Spinner.FRAMES[int(time.time() * 12) % len(Spinner.FRAMES)]
    head_len = 10
    head = f" {c256(51)}{spin}{RESET} {BOLD}{label:<5}{RESET} "

    if total and total > 0:
        pct = min(done / total, 1.0)
        tail_plain = f" {pct * 100:5.1f}%"
        cand = {
            "speed": f" {speed / MB:.1f}MB/s" if speed else "",
            "eta": f" ETA {fmt_time(eta)}" if eta is not None else "",
            "size": f" {done / MB:.1f}/{total / MB:.1f}MB",
        }
        used = head_len + len(tail_plain)
        chosen = set()
        for key in ("speed", "eta", "size"):
            e = cand[key]
            if e and cols - 1 - used - len(e) >= 12:
                chosen.add(key)
                used += len(e)
        extras = "".join(cand[k] for k in ("size", "speed", "eta") if k in chosen)

        barw = max(8, min(30, cols - 1 - used))
        filled = int(barw * pct)
        bar = ""
        for i in range(filled):
            bar += c256(GRADIENT[int(i / barw * (len(GRADIENT) - 1))]) + "█"
        bar += f"{DIM}{'░' * (barw - filled)}{RESET}"
        line = f"{head}{bar}{RESET} {BOLD}{pct * 100:5.1f}%{RESET}{DIM}{extras}{RESET}"
    else:
        txt = f"{done / MB:.1f} MB"
        if speed:
            txt += f"  {speed / MB:.1f}MB/s"
        line = f"{head}\033[1;32m{txt}{RESET}"

    sys.stdout.write(f"\r\033[K{line}")
    sys.stdout.flush()


def clear_line():
    sys.stdout.write("\r\033[K")
    sys.stdout.flush()


def get_key():
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        ch = sys.stdin.read(1)
        if ch == "\x1b":
            seq = sys.stdin.read(2)
            if seq == "[A":
                return "UP"
            elif seq == "[B":
                return "DOWN"
        elif ch in ("\r", "\n"):
            return "ENTER"
        elif ch in ("\x03", "q", "Q"):
            return "CANCEL"
        return ch
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)


def arrow_select(options, prompt="Use ▲/▼ then ENTER"):
    if not options:
        return None

    selected = 0
    total = len(options)
    hide_cursor()

    try:
        while True:
            cols = W()
            print(f"\r\033[K {BOLD}{fit(prompt, cols - 3)}{RESET}")
            for idx, opt in enumerate(options):
                txt = fit(opt, cols - 6)
                if idx == selected:
                    color = c256(GRADIENT[idx % len(GRADIENT)])
                    print(f"\r\033[K {color}{BOLD}❯ {txt}{RESET}")
                else:
                    print(f"\r\033[K   {DIM}{txt}{RESET}")

            key = get_key()
            if key == "UP":
                selected = (selected - 1) % total
            elif key == "DOWN":
                selected = (selected + 1) % total
            elif key in ("ENTER", "CANCEL"):
                sys.stdout.write(f"\033[{total + 1}A\r\033[J")
                if key == "ENTER":
                    print(f" \033[1;32m✔{RESET} {BOLD}{fit(options[selected], W() - 5)}{RESET}")
                    return selected
                print(f" \033[1;31m✘{RESET} {DIM}Cancelled{RESET}")
                return None

            sys.stdout.write(f"\033[{total + 1}A")
            sys.stdout.flush()
    finally:
        show_cursor()


def out_dir():
    d = "/storage/emulated/0/Download"
    try:
        os.makedirs(d, exist_ok=True)
        if os.access(d, os.W_OK):
            return d
    except OSError:
        pass
    return os.getcwd()


def sanitize(name):
    return re.sub(r'[\\/*?:"<>|]', "", name)[:60].strip()


def show(rows):
    print()
    for k, v in rows:
        print(f"  {c256(51)}{k:<9}{RESET}{fit(v, W() - 13)}")
        time.sleep(0.05)
    print()


def report(title, folder):
    ok(f"Done: {title}")
    ok(f"Folder: {short_path(folder)}")


def download_file(url, path):
    try:
        r = requests.get(url, headers=UA, stream=True, timeout=60)
        r.raise_for_status()
        total = int(r.headers.get("content-length", 0))
        done = 0
        start = time.time()
        label = "Video" if path.endswith(".mp4") else "Audio"
        hide_cursor()
        with open(path, "wb") as f:
            for chunk in r.iter_content(65536):
                if chunk:
                    f.write(chunk)
                    done += len(chunk)
                    speed = done / max(time.time() - start, 0.001)
                    eta = (total - done) / speed if total and speed else None
                    render_bar(done, total, label, speed, eta)
        render_bar(done, done, label)
        print()
        show_cursor()
        return True
    except requests.exceptions.ConnectionError:
        clear_line(); show_cursor()
        err("Internet connection lost")
    except requests.exceptions.Timeout:
        clear_line(); show_cursor()
        err("Connection timed out")
    except Exception as e:
        clear_line(); show_cursor()
        err(f"Download failed: {e}")
    return False


def ytdlp_download(url, mode, folder):
    if not shutil.which("ffmpeg"):
        err("ffmpeg not found. Install it: pkg install ffmpeg")
        return False

    stages = Stages()

    def label_for(d):
        if mode != "mp4":
            return "Audio"
        vcodec = (d.get("info_dict") or {}).get("vcodec")
        return "Video" if vcodec and vcodec != "none" else "Audio"

    def hook(d):
        status = d.get("status")
        if status == "downloading":
            if stages.key:
                stages.finish()
                hide_cursor()
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            done = d.get("downloaded_bytes", 0)
            render_bar(done, total, label_for(d), d.get("speed"), d.get("eta"))
        elif status == "finished":
            stages.finish()
            done = d.get("downloaded_bytes") or d.get("total_bytes") or 0
            render_bar(done, done, label_for(d))
            print()

    def pp_hook(d):
        status = d.get("status")
        key = PP_KEYS.get(d.get("postprocessor", ""))
        if not key:
            return
        if status == "started":
            stages.begin(key, *STAGES[key])
        elif status == "finished" and stages.key == key:
            stages.finish()

    opts = {
        "outtmpl": os.path.join(folder, "%(title).60s.%(ext)s"),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "logger": StageLogger(stages),
        "progress_hooks": [hook],
        "postprocessor_hooks": [pp_hook],
    }

    if mode == "mp4":
        opts["format"] = "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best"
        opts["merge_output_format"] = "mp4"
    else:
        opts["format"] = "bestaudio/best"
        opts["postprocessors"] = [
            {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "0"},
            {"key": "FFmpegMetadata", "add_metadata": True},
        ]
        if mode == "cover":
            opts["writethumbnail"] = True
            opts["postprocessors"] += [
                {"key": "FFmpegThumbnailsConvertor", "format": "jpg", "when": "before_dl"},
                {"key": "EmbedThumbnail"},
            ]
            opts["postprocessor_args"] = {
                "thumbnailsconvertor+ffmpeg_o": ["-vf", SQUARE_CROP]
            }

    stages.begin("info", *STAGES["info"])
    try:
        with yt_dlp.YoutubeDL(opts) as y:
            inf = y.extract_info(url, download=True)
        stages.finish()
        show_cursor()
        report((inf or {}).get("title", ""), folder)
        return True
    except yt_dlp.utils.DownloadError as e:
        stages.abort(); clear_line(); show_cursor()
        err(f"Failed: {str(e)[-300:]}")
    except Exception as e:
        stages.abort(); clear_line(); show_cursor()
        err(f"An error occurred: {e}")
    return False


def tiktok(url, mode, folder):
    spin = Spinner("Fetching TikTok info...").start()
    try:
        d = requests.post(TIKWM, data={"url": url, "hd": 1},
                          headers=UA, timeout=15).json()
        if d.get("code") != 0:
            raise RuntimeError(d.get("msg", "unknown"))
        inf = d["data"]
        spin.stop("TikTok info loaded")
    except Exception:
        spin.stop("TikWM failed, using yt-dlp...", success=False)
        return ytdlp_download(url, mode, folder)

    user = inf.get("author", {}).get("unique_id", "unknown")
    title = inf.get("title") or ""
    name = sanitize(title) or f"tiktok_{inf.get('id', 'video')}"
    show([
        ("Account", f"@{user}"),
        ("Title", title or "-"),
        ("Views", num(inf.get("play_count"))),
        ("Likes", num(inf.get("digg_count"))),
    ])

    if mode == "mp4":
        link = inf.get("play") or inf.get("hdplay") or inf.get("wmplay")
        ext = "mp4"
    else:
        link = inf.get("music")
        ext = "mp3"
    if not link:
        err("Download link not found")
        return False

    if download_file(link, os.path.join(folder, f"{name}.{ext}")):
        report(f"{name}.{ext}", folder)
        return True
    return False


def search(keyword, mode, folder):
    opts = {"quiet": True, "no_warnings": True, "extract_flat": True,
            "skip_download": True}
    spin = Spinner(f"Searching '{keyword}'...").start()
    try:
        with yt_dlp.YoutubeDL(opts) as y:
            res = y.extract_info(f"ytsearch8:{keyword}", download=False)
        items = [e for e in (res.get("entries") or []) if e]
    except Exception as e:
        spin.stop(f"Search failed: {e}", success=False)
        return
    if not items:
        spin.stop("No results found", success=False)
        return
    spin.stop(f"Found {len(items)} results")

    options = [
        f"{e.get('title') or '-'} · {e.get('uploader') or e.get('channel') or '-'}"
        for e in items
    ]

    choice = arrow_select(options, "Pick a video · ▲/▼ · ENTER · Q cancel")
    if choice is None:
        info("Search cancelled.")
        return

    pick = items[choice]
    ytdlp_download(pick.get("url") or pick.get("webpage_url"), mode, folder)


def run_download(url, mode, folder):
    if not (url.startswith("http://") or url.startswith("https://")):
        err(f"Invalid URL: {url}")
        return False
    if "tiktok.com" in url:
        return tiktok(url, mode, folder)
    return ytdlp_download(url, mode, folder)


def main():
    folder = out_dir()
    menu_items = [
        "Download Video (MP4)",
        "Download Audio (MP3)",
        "Download Audio + Cover Art",
        "Search YouTube Videos",
        "Exit",
    ]

    clear_screen()
    banner()
    boot(folder)

    while True:
        choice = arrow_select(menu_items, "MENU · ▲/▼ select · ENTER confirm")

        if choice is None or choice == 4:
            sp = Spinner("Shutting down...").start()
            time.sleep(0.5)
            sp.stop("See you next time!")
            break

        target_mode = ["mp4", "mp3", "cover"][choice] if choice < 3 else "mp4"

        try:
            if choice == 3:
                query = ask("Search keyword:")
                if query:
                    search(query, target_mode, folder)
                else:
                    info("Search cancelled (empty input).")
            else:
                link = ask("URL:")
                if link:
                    run_download(link, target_mode, folder)
                else:
                    info("Download cancelled (empty input).")
        except (KeyboardInterrupt, EOFError):
            show_cursor()
            print("\nCancelled.")

        print()
        try:
            input(f"{DIM} Press Enter to return to menu...{RESET}")
        except (KeyboardInterrupt, EOFError):
            pass

        clear_screen()
        banner(animate=False)
        rule()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.stdout.write("\033[?25h\nCancelled\n")
        sys.exit(130)