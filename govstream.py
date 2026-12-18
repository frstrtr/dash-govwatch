#!/usr/bin/env python3
"""govstream.py - stream the govwatch view in colour as a video (YouTube Live or any RTMP ingest).

  python3 govstream.py preview              one PNG frame (path printed at the end)
  python3 govstream.py file test.flv        local test recording, no network
  python3 govstream.py youtube              live stream; the key is read from ~/.config/govstream/key

  Run govwatch on another machine over ssh, pass options to govwatch after "--":
  python3 govstream.py youtube --ssh user@node --ssh-opts "-i ~/.ssh/id_ed25519" -- --highlight fef74843

One long-running "govwatch.py --frames" process sends a frame every refresh, so its
per-session columns and the change feed keep their state; it is restarted if it ends.
ffmpeg draws each colour with its own drawtext layer: the same monospaced grid with the
characters of other colours replaced by spaces, so the layers line up exactly.
Python standard library only; needs ffmpeg with libx264 and the drawtext filter.
"""
import argparse
import os
import re
import shlex
import signal
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
COLS, ROWS = 150, 40
W, H = 1920, 1080
FONTSIZE, X0, Y0, LSP = 20, 24, 18, 3
BG = "0x0D1117"

# layer name -> font colour
LAYERS = {
    "text": "0xC9D1D9", "white": "0xFFFFFF", "dim": "0x6E7681", "red": "0xF85149",
    "green": "0x3FB950", "yellow": "0xD29922", "magenta": "0xD2A8FF", "cyan": "0x39C5CF",
}
SGR_COLOR = {"31": "red", "32": "green", "33": "yellow", "35": "magenta", "36": "cyan"}
ANSI = re.compile(r"\x1b\[([0-9;]*)m")
# Glyphs that span the full line box, appended off-screen (x > frame width) to every line.
# drawtext (ffmpeg 6.1) stops drawing at the first empty line, and equal line boxes keep
# the colour layers aligned.
ANCHOR_COL, ANCHOR = 175, "█▁gjpqy|ÅÉ"
FEED = {}


MUSIC_EXT = (".xm", ".s3m", ".mod", ".it", ".ogg", ".mp3", ".wav", ".flac")


def music_input(args):
    """ffmpeg input args for the music loop (tracker modules play through libopenmpt)."""
    path = os.path.expanduser(args.music)
    if os.path.isdir(path):
        files = sorted(os.path.join(path, f) for f in os.listdir(path) if f.lower().endswith(MUSIC_EXT))
    else:
        files = [path] if os.path.isfile(path) else []
    if not files:
        print("music: none found at %s, streaming silence" % path, file=sys.stderr)
        return ["-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo"]
    print("music: %s" % ", ".join(os.path.basename(f) for f in files), file=sys.stderr)
    if len(files) == 1:
        return ["-re", "-stream_loop", "-1", "-i", files[0]]
    work = args.work_dir or "/dev/shm/govstream"
    os.makedirs(work, exist_ok=True)
    lst = os.path.join(work, "playlist.txt")
    with open(lst, "w") as f:
        for p in files:
            f.write("file '%s'\n" % p.replace("'", "'\\''"))
    return ["-re", "-stream_loop", "-1", "-f", "concat", "-safe", "0", "-i", lst]


def parse_args():
    argv = sys.argv[1:]
    passthrough = []
    if "--" in argv:
        i = argv.index("--")
        argv, passthrough = argv[:i], argv[i + 1:]
    ap = argparse.ArgumentParser(description="Stream the govwatch view as video.",
                                 epilog="Arguments after -- are passed to govwatch.py.")
    ap.add_argument("mode", choices=["preview", "file", "youtube"])
    ap.add_argument("out", nargs="?", help="output file for the file mode (e.g. test.flv)")
    ap.add_argument("--ssh", default="", help="run govwatch on this ssh destination (user@host); default: here")
    ap.add_argument("--ssh-opts", default="", help='extra ssh options, e.g. "-i ~/.ssh/id_ed25519 -p 2222"')
    ap.add_argument("--remote-cmd", default="python3 -u govwatch.py",
                    help="govwatch command on the ssh destination (default: python3 -u govwatch.py)")
    ap.add_argument("--url", default="rtmp://a.rtmp.youtube.com/live2",
                    help="RTMP ingest URL without the key (use the Stream URL from YouTube Studio)")
    ap.add_argument("--key-file", default="~/.config/govstream/key", help="file holding the stream key")
    ap.add_argument("--fps", type=int, default=10, help="video frame rate (default 10)")
    ap.add_argument("--bitrate", default="2500k", help="video bitrate cap (default 2500k)")
    ap.add_argument("--font", default="/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
                    help="monospaced TTF font")
    ap.add_argument("--music", default="~/.config/govstream/music",
                    help="music file or folder played in a loop (.xm .s3m .mod .it .ogg .mp3 .wav .flac); "
                         "none found = silence. chiptune.py writes an original track")
    ap.add_argument("--music-volume", default="0.5", help="music volume factor (default 0.5)")
    ap.add_argument("--work-dir", default="", help="where the text layers live (default: /dev/shm/govstream)")
    args = ap.parse_args(argv)
    if args.mode == "file" and not args.out:
        ap.error("the file mode needs an output path")
    args.passthrough = passthrough
    if not args.work_dir:
        base = "/dev/shm" if os.path.isdir("/dev/shm") else tempfile.gettempdir()
        args.work_dir = os.path.join(base, "govstream")
    return args


def parse(text):
    """ANSI text -> list of lines, each a list of (char, layer)."""
    rows = []
    for raw in text.rstrip("\n").split("\n"):
        cells, style, pos = [], {"color": None, "bold": False, "dim": False}, 0
        for m in ANSI.finditer(raw):
            for ch in raw[pos:m.start()]:
                cells.append((ch, layer_of(style)))
            for code in (m.group(1) or "0").split(";"):
                if code in ("", "0"):
                    style = {"color": None, "bold": False, "dim": False}
                elif code == "1":
                    style["bold"] = True
                elif code == "2":
                    style["dim"] = True
                elif code in SGR_COLOR:
                    style["color"] = SGR_COLOR[code]
            pos = m.end()
        for ch in raw[pos:]:
            cells.append((ch, layer_of(style)))
        rows.append(cells)
    return rows


def layer_of(style):
    if style["color"]:
        return style["color"]
    if style["dim"]:
        return "dim"
    return "white" if style["bold"] else "text"


def write_layers(rows, work_dir):
    os.makedirs(work_dir, exist_ok=True)
    for name in LAYERS:
        lines = []
        for cells in rows:
            line = "".join(ch if lay == name else " " for ch, lay in cells)
            lines.append(line[:ANCHOR_COL].ljust(ANCHOR_COL) + ANCHOR)
        tmp = os.path.join(work_dir, name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        os.replace(tmp, os.path.join(work_dir, name + ".txt"))


def feed_command(args):
    gw = ["--frames", "--color"] + args.passthrough
    if args.ssh:
        remote = "COLUMNS=%d LINES=%d %s %s" % (COLS, ROWS, args.remote_cmd, " ".join(shlex.quote(a) for a in gw))
        return (["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=20"] + shlex.split(args.ssh_opts)
                + [args.ssh, remote]), None
    env = dict(os.environ, COLUMNS=str(COLS), LINES=str(ROWS))
    return [sys.executable, "-u", os.path.join(HERE, "govwatch.py")] + gw, env


def frames(args):
    """Yield ANSI frames from one govwatch --frames process; restart it if it ends."""
    cmd, env = feed_command(args)
    while True:
        # stdin stays an open pipe: when this script ends, govwatch sees EOF and exits (also over ssh)
        proc = subprocess.Popen(cmd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL)
        FEED["proc"] = proc
        buf = b""
        while True:
            chunk = proc.stdout.read1(65536)
            if not chunk:
                break
            buf += chunk
            while b"\f" in buf:
                frame, buf = buf.split(b"\f", 1)
                yield frame.decode("utf-8", "replace")
        proc.wait()
        print(time.strftime("%H:%M:%S"), "view feed ended (rc %s); restarting in 15 s" % proc.returncode,
              file=sys.stderr, flush=True)
        time.sleep(15)


def stop_feed():
    p = FEED.get("proc")
    if p and p.poll() is None:
        p.stdin.close()
        p.terminate()


def vfilter(args):
    parts = []
    for name, color in LAYERS.items():
        parts.append("drawtext=fontfile=%s:textfile=%s/%s.txt:reload=1:expansion=none:fontsize=%d:"
                     "fontcolor=%s:x=%d:y=%d:line_spacing=%d"
                     % (args.font, args.work_dir, name, FONTSIZE, color, X0, Y0, LSP))
    return ",".join(parts)


def main():
    args = parse_args()
    feed = frames(args)
    write_layers(parse(next(feed)), args.work_dir)
    if args.mode == "preview":
        out = os.path.join(args.work_dir, "preview.png")
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi",
                        "-i", "color=c=%s:s=%dx%d" % (BG, W, H), "-vf", vfilter(args), "-frames:v", "1", out],
                       check=True)
        stop_feed()
        print(out, flush=True)
        return
    if args.mode == "youtube":
        with open(os.path.expanduser(args.key_file)) as f:
            key = f.read().strip()
        if not key:
            sys.exit("empty stream key in %s" % args.key_file)
        dest = ["-f", "flv", args.url.rstrip("/") + "/" + key]
    else:
        dest = ["-y", "-f", "flv", args.out]

    def refresher():
        for frame in feed:  # the last frame stays on screen while the feed restarts
            write_layers(parse(frame), args.work_dir)

    threading.Thread(target=refresher, daemon=True).start()
    audio = music_input(args)
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "warning", "-re",
           "-f", "lavfi", "-i", "color=c=%s:s=%dx%d:r=%d" % (BG, W, H, args.fps),
           ] + audio + [
           "-vf", vfilter(args), "-c:v", "libx264", "-preset", "veryfast", "-tune", "stillimage", "-threads", "2",
           "-pix_fmt", "yuv420p", "-g", str(args.fps * 2),
           "-b:v", args.bitrate, "-maxrate", args.bitrate, "-bufsize", str(2 * int(args.bitrate.rstrip("k"))) + "k",
           "-af", "volume=%s,aresample=44100" % args.music_volume, "-ac", "2",
           "-c:a", "aac", "-b:a", "96k", "-ar", "44100"] + dest
    proc = subprocess.Popen(cmd)

    def stop(*_):
        stop_feed()
        proc.terminate()
        os._exit(0)

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    rc = proc.wait()
    stop_feed()
    sys.exit(rc)


if __name__ == "__main__":
    main()
