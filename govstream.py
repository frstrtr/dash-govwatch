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
    "green": "0x3FB950", "yellow": "0xD29922", "magenta": "0xD2A8FF", "cyan": "0x39C5CF", "blue": "0x58A6FF",
}
SGR_COLOR = {"31": "red", "32": "green", "33": "yellow", "34": "blue", "35": "magenta", "36": "cyan", "37": "white"}
ANSI = re.compile(r"\x1b\[([0-9;]*)m")
# Glyphs that span the full line box, appended off-screen (x > frame width) to every line.
# drawtext (ffmpeg 6.1) stops drawing at the first empty line, and equal line boxes keep
# the colour layers aligned.
ANCHOR_COL, ANCHOR = 175, "█▁gjpqy|ÅÉ"
FEED = {}


MUSIC_EXT = (".xm", ".s3m", ".mod", ".it", ".ogg", ".mp3", ".wav", ".flac")


RATE = 44100
SECOND = RATE * 4                   # bytes: 16-bit stereo


def music_files(path):
    path = os.path.expanduser(path)
    if os.path.isdir(path):
        return sorted(os.path.join(path, f) for f in os.listdir(path) if f.lower().endswith(MUSIC_EXT))
    return [path] if os.path.isfile(path) else []


def pump_music(args, pipe):
    """Play the music into the video encoder's stdin as plain PCM, round after round.

    Each file gets its own decoder (tracker modules through libopenmpt), so formats can be
    mixed, a file that can't be played is skipped, and files added to the folder join at the
    next round. Nothing to play = silence."""
    shown, bad = None, set()
    try:
        while True:
            files = music_files(args.music)
            if files != shown:
                shown = files
                print("music: %s" % (", ".join(os.path.basename(f) for f in files)
                                     or "none found at %s, streaming silence" % os.path.expanduser(args.music)),
                      file=sys.stderr, flush=True)
            played = 0
            for path in files:
                dec = subprocess.Popen(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "quiet", "-i", "file:" + path,
                                        "-map", "0:a:0", "-f", "s16le", "-ar", str(RATE), "-ac", "2", "pipe:1"],
                                       stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)
                n = 0
                while True:
                    chunk = dec.stdout.read(16384)
                    if not chunk:
                        break
                    pipe.write(chunk)
                    n += len(chunk)
                dec.wait()
                if not n and path not in bad:
                    bad.add(path)
                    print("music: can't play %s, skipped" % os.path.basename(path), file=sys.stderr, flush=True)
                played += n
            if played < SECOND:
                pipe.write(bytes(SECOND))
    except (OSError, ValueError):   # the encoder has ended
        pass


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
                         "formats can be mixed; none found = silence. chiptune.py writes an original track")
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
        # the keep-alives end a dead connection within a minute; without them the picture would freeze for good
        return (["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=20", "-o", "ServerAliveInterval=15",
                 "-o", "ServerAliveCountMax=3"] + shlex.split(args.ssh_opts)
                + [args.ssh, remote]), None
    env = dict(os.environ, COLUMNS=str(COLS), LINES=str(ROWS))
    return [sys.executable, "-u", os.path.join(HERE, "govwatch.py")] + gw, env


def frames(args):
    """Yield ANSI frames from one govwatch --frames process; restart it if it ends."""
    cmd, env = feed_command(args)
    while True:
        # stdin stays an open pipe: when this script ends, govwatch sees EOF and exits (also over ssh)
        errors = tempfile.TemporaryFile()
        proc = subprocess.Popen(cmd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors)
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
        if FEED.get("stop"):
            return
        errors.seek(0)
        why = errors.read().decode("utf-8", "replace").strip().splitlines()[-1:]
        errors.close()
        if proc.returncode == 2 and why and "error:" in why[0]:     # a wrong option: another try won't help
            print(why[0], file=sys.stderr, flush=True)
            os._exit(2)
        print(time.strftime("%H:%M:%S"), "view feed ended (rc %s%s); restarting in 15 s"
              % (proc.returncode, ": " + why[0][:200] if why else ""), file=sys.stderr, flush=True)
        time.sleep(15)


class Stop(Exception):
    pass


def on_signal(*_):
    for sig in (signal.SIGINT, signal.SIGTERM):     # one is enough, the clean-up must not be cut short
        signal.signal(sig, signal.SIG_IGN)
    raise Stop


def end_encoder(proc, wait=10):
    """Let ffmpeg close the output; never leave it behind, even when it hangs."""
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(wait)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def relay_log(pipe, key):
    """ffmpeg's messages without the stream key (it prints the full URL in errors) and two harmless notes."""
    for line in pipe:
        line = line.decode("utf-8", "replace")
        if "Guessed Channel Layout" in line or "Thread message queue blocking" in line:
            continue
        sys.stderr.write(line.replace(key, "<key>") if key else line)
        sys.stderr.flush()


def stop_feed():
    FEED["stop"] = True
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
    try:
        write_layers(parse(next(feed)), args.work_dir)
    except KeyboardInterrupt:
        stop_feed()
        sys.exit(130)
    if args.mode == "preview":
        out = os.path.join(args.work_dir, "preview.png")
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi",
                        "-i", "color=c=%s:s=%dx%d" % (BG, W, H), "-vf", vfilter(args), "-frames:v", "1", out],
                       check=True)
        stop_feed()
        print(out, flush=True)
        return
    key = ""
    if args.mode == "youtube":
        with open(os.path.expanduser(args.key_file)) as f:
            key = f.read().strip()
        if not key:
            sys.exit("empty stream key in %s" % args.key_file)
        dest = ["-f", "flv", args.url.rstrip("/") + "/" + key]
    else:
        dest = ["-y", "-f", "flv", args.out]

    def refresher():
        failed = False
        for frame in feed:  # the last frame stays on screen while the feed restarts
            try:
                write_layers(parse(frame), args.work_dir)
                failed = False
            except OSError as e:        # e.g. the disk is full: say so once and go on with the next frame
                if not failed:
                    print(time.strftime("%H:%M:%S"), "can't update the picture: %s" % e, file=sys.stderr, flush=True)
                failed = True

    threading.Thread(target=refresher, daemon=True).start()
    # The sound comes from this script through a pipe: when the script ends in any way, the pipe
    # closes and -shortest ends the stream too.
    cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "warning", "-re",
           "-f", "lavfi", "-i", "color=c=%s:s=%dx%d:r=%d" % (BG, W, H, args.fps),
           "-thread_queue_size", "64", "-f", "s16le", "-ar", str(RATE), "-ac", "2", "-i", "pipe:0", "-shortest",
           "-map", "0:v", "-map", "1:a", "-vf", vfilter(args), "-c:v", "libx264", "-preset", "veryfast", "-tune", "stillimage", "-threads", "2",
           "-pix_fmt", "yuv420p", "-g", str(args.fps * 2),
           "-b:v", args.bitrate, "-maxrate", args.bitrate, "-bufsize", str(2 * int(args.bitrate.rstrip("k"))) + "k",
           "-af", "volume=%s" % args.music_volume,
           "-c:a", "aac", "-b:a", "96k"] + dest
    # its own session: Ctrl-C reaches this script only, which then ends ffmpeg once and cleanly
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    log = threading.Thread(target=relay_log, args=(proc.stderr, key), daemon=True)
    log.start()
    try:
        signal.signal(signal.SIGINT, on_signal)
        signal.signal(signal.SIGTERM, on_signal)
        threading.Thread(target=pump_music, args=(args, proc.stdin), daemon=True).start()
        rc = proc.wait()
    except Stop:
        rc = 0
    stop_feed()
    end_encoder(proc)
    log.join(2)                      # the last messages
    sys.stderr.flush()
    os._exit(rc if rc >= 0 else 1)   # the feed and music threads may still be blocked on a pipe


if __name__ == "__main__":
    main()
