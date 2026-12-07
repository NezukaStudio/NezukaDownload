#!/usr/bin/env python3
import os
import re
import shutil
import sys
import termios
import tty

import requests
import yt_dlp

VERSION = "3.3"
TIKWM = "https://www.tikwm.com/api/"
UA = {"User-Agent": "Mozilla/5.0 (Linux; Android 10) AppleWebKit/537.36"}

# Force cover art to 1x1 (center crop). Already-square images stay unchanged.
SQUARE_CROP = "crop='min(iw,ih)':'min(iw,ih)'"


def info(m): print(f"[*] {m}")
def ok(m): print(f"[✓] {m}")
def err(m): print(f"[!] {m}", file=sys.stderr)
def num(x): return f"{int(x or 0):,}"


def get_key():
    """Membaca input tombol terminal secara langsung (raw mode)."""
    fd = sys.stdin.fileno()
    old_settings = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        ch = sys.stdin.read(1)
        if ch == "\x1b":
            ch2 = sys.stdin.read(1)
            if ch2 == "[":
                ch3 = sys.stdin.read(1)
                if ch3 == "A":
                    return "UP"
                elif ch3 == "B":
                    return "DOWN"
        elif ch in ("\r", "\n"):
            return "ENTER"
        elif ch in ("\x03", "q", "Q"):
            return "CANCEL"
        return ch
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)


def arrow_select(options, prompt="Gunakan tombol UP / DOWN lalu tekan ENTER:"):
    """Menampilkan pilihan menu yang dapat dinavigasi dengan panah Termux."""
    if not options:
        return None

    selected = 0
    total = len(options)

    # Sembunyikan kursor
    sys.stdout.write("\033[?25l")
    sys.stdout.flush()

    try:
        while True:
            print(f"\r\033[K{prompt}")
            for idx, opt in enumerate(options):
                if idx == selected:
                    print(f"\r\033[K\033[1;32m ❯ {opt}\033[0m")
                else:
                    print(f"\r\033[K   {opt}")

            key = get_key()
            if key == "UP":
                selected = (selected - 1) % total
            elif key == "DOWN":
                selected = (selected + 1) % total
            elif key == "ENTER":
                print()
                return selected
            elif key == "CANCEL":
                print()
                return None

            # Kembalikan posisi kursor ke baris judul menu
            sys.stdout.write(f"\033[{total + 1}A")
            sys.stdout.flush()
    finally:
        # Munculkan kembali kursor
        sys.stdout.write("\033[?25h")
        sys.stdout.flush()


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

    options = [
        f"{(e.get('title') or '-')[:38]:<40} - {(e.get('uploader') or e.get('channel') or '-')[:18]}"
        for e in items
    ]

    choice = arrow_select(options, "[?] Pilih video (UP/DOWN lalu ENTER, tekan Q untuk batal):")
    if choice is None:
        info("Pencarian dibatalkan.")
        return

    pick = items[choice]
    ytdlp_download(pick.get("url") or pick.get("webpage_url"), mode, folder)


def run_download(url, mode, folder):
    if not url.startswith("http"):
        err(f"Bukan URL valid: {url}")
        return False
    if "tiktok.com" in url:
        return tiktok(url, mode, folder)
    return ytdlp_download(url, mode, folder)


def main():
    folder = out_dir()
    menu_items = [
        "Download Video (MP4)",
        "Download Audio (MP3)",
        "Download Audio + Cover Art (MP3)",
        "Cari Video YouTube",
        "Keluar"
    ]

    while True:
        pilihan = arrow_select(menu_items, f"[*] MENU UTAMA v{VERSION} (Gunakan tombol ▲/▼ lalu ENTER):")

        if pilihan is None or pilihan == 4:
            info("Program selesai.")
            break

        target_mode = ["mp4", "mp3", "cover"][pilihan] if pilihan < 3 else "mp4"

        try:
            if pilihan == 3:
                query = input("\n[?] Masukkan judul / kata kunci pencarian: ").strip()
                if query:
                    search(query, target_mode, folder)
            else:
                link = input("\n[?] Masukkan URL: ").strip()
                if link:
                    run_download(link, target_mode, folder)
        except (KeyboardInterrupt, EOFError):
            print("\nDibatalkan.")

        print()
        input("[Tekan Enter untuk kembali ke menu...]")
        print()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nCancelled")
        sys.exit(130)