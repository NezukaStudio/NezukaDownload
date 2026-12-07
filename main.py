#!/usr/bin/env python3
import argparse
import os
import re
import shutil
import sys

import requests
import yt_dlp

VERSION = "3.1"
TIKWM = "https://www.tikwm.com/api/"
UA = {"User-Agent": "Mozilla/5.0 (Linux; Android 10) AppleWebKit/537.36"}

# Force cover art to 1x1 (center crop). Already-square images stay unchanged.
SQUARE_CROP = "crop='min(iw,ih)':'min(iw,ih)'"


def info(m): print(f"[*] {m}")
def ok(m): print(f"[✓] {m}")
def err(m): print(f"[!] {m}", file=sys.stderr)
def num(x): return f"{int(x or 0):,}"


def out_dir(custom=None):
    d = custom or "/storage/emulated/0/Download"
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
        print(f"  {k:<8}{v}")
    print()


def bar(done, total):
    mb = done / 1048576
    if total:
        print(f"\r  {done / total * 100:5.1f}%  {mb:.1f}/{total / 1048576:.1f} MB ",
              end="", flush=True)
    else:
        print(f"\r  {mb:.1f} MB ", end="", flush=True)


def download_file(url, path):
    try:
        r = requests.get(url, headers=UA, stream=True, timeout=60)
        r.raise_for_status()
        total = int(r.headers.get("content-length", 0))
        done = 0
        with open(path, "wb") as f:
            for chunk in r.iter_content(65536):
                if chunk:
                    f.write(chunk)
                    done += len(chunk)
                    bar(done, total)
        print()
        ok(f"Saved: {path}")
        return True
    except requests.exceptions.ConnectionError:
        print(); err("No internet connection")
    except requests.exceptions.Timeout:
        print(); err("Request timed out")
    except Exception as e:
        print(); err(f"Failed: {e}")
    return False


def ytdlp_download(url, mode, folder):
    if not shutil.which("ffmpeg"):
        err("ffmpeg not found. Run: pkg install ffmpeg")
        return False

    def hook(d):
        if d["status"] == "downloading":
            bar(d.get("downloaded_bytes", 0),
                d.get("total_bytes") or d.get("total_bytes_estimate") or 0)
        elif d["status"] == "finished":
            print()

    opts = {
        "outtmpl": os.path.join(folder, "%(uploader)s_%(title).60s.%(ext)s"),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "progress_hooks": [hook],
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

    info("Downloading...")
    try:
        with yt_dlp.YoutubeDL(opts) as y:
            inf = y.extract_info(url, download=True)
        ok(f"Done: {(inf or {}).get('title', '')}")
        ok(f"Folder: {folder}")
        return True
    except yt_dlp.utils.DownloadError as e:
        err(f"Failed: {str(e)[-300:]}")
    except Exception as e:
        err(f"Error: {e}")
    return False


def tiktok(url, mode, folder):
    info("Fetching TikTok info...")
    try:
        d = requests.post(TIKWM, data={"url": url, "hd": 1},
                          headers=UA, timeout=15).json()
        if d.get("code") != 0:
            raise RuntimeError(d.get("msg", "unknown"))
        inf = d["data"]
    except Exception as e:
        err(f"TikWM failed ({e}), falling back to yt-dlp...")
        return ytdlp_download(url, mode, folder)

    user = inf.get("author", {}).get("unique_id", "unknown")
    title = inf.get("title") or "video"
    name = sanitize(f"{user}_{title}")
    show([
        ("Account", f"@{user}"),
        ("Title", title[:60]),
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
    return download_file(link, os.path.join(folder, f"{name}.{ext}"))


def search(keyword, mode, folder):
    info(f"Searching '{keyword}'...")
    opts = {"quiet": True, "no_warnings": True, "extract_flat": True,
            "skip_download": True}
    try:
        with yt_dlp.YoutubeDL(opts) as y:
            res = y.extract_info(f"ytsearch8:{keyword}", download=False)
        items = [e for e in (res.get("entries") or []) if e]
    except Exception as e:
        err(f"Search failed: {e}")
        return
    if not items:
        err("No results")
        return

    print()
    for i, e in enumerate(items, 1):
        title = (e.get("title") or "-")[:40]
        ch = (e.get("uploader") or e.get("channel") or "-")[:18]
        print(f"  [{i}] {title}  - {ch}")
    print()
    try:
        c = input("  Pick a number (Enter = cancel): ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return
    if not c.isdigit() or not 1 <= int(c) <= len(items):
        return
    pick = items[int(c) - 1]
    ytdlp_download(pick.get("url") or pick.get("webpage_url"), mode, folder)


def main():
    p = argparse.ArgumentParser(
        prog="dwn",
        description="Download videos/audio from TikTok, YouTube, Instagram, Facebook, X, and more.",
        epilog=("examples:\n"
                "  dwn <url>        download video (MP4)\n"
                "  dwn -a <url>     download audio (MP3)\n"
                "  dwn -c <url>     MP3 + square cover art\n"
                "  dwn -s <query>   search YouTube"),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("target", nargs="*", help="URL or search query")
    p.add_argument("-a", "--audio", action="store_true", help="download MP3")
    p.add_argument("-c", "--cover", action="store_true", help="MP3 with square cover art")
    p.add_argument("-s", "--search", action="store_true", help="search YouTube")
    p.add_argument("-o", "--out", metavar="DIR", help="output folder")
    p.add_argument("-v", "--version", action="version", version=f"dwn {VERSION}")
    args = p.parse_args()

    if not args.target:
        p.print_help()
        return 0

    mode = "cover" if args.cover else "mp3" if args.audio else "mp4"
    folder = out_dir(args.out)

    if args.search:
        search(" ".join(args.target), mode, folder)
        return 0

    code = 0
    for url in args.target:
        if not url.startswith("http"):
            err(f"Not a URL: {url}")
            code = 1
            continue
        if "tiktok.com" in url:
            good = tiktok(url, mode, folder)
        else:
            good = ytdlp_download(url, mode, folder)
        if not good:
            code = 1
    return code


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nCancelled")
        sys.exit(130)