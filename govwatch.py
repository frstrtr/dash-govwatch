#!/usr/bin/env python3
"""govwatch.py - live terminal view of Dash governance proposals and votes.

Read-only. It only runs dash-cli queries: getblockcount, getblockhash,
getblockheader, getblock, getblockstats, getrawtransaction (coinbase of a block),
getgovernanceinfo, getsuperblockbudget, getzmqnotifications,
gobject count / list / getcurrentvotes, masternode count / list / payments.
It never votes and never writes to the node. Python standard library only.

  python3 govwatch.py                 live view, refresh every 30 s, Ctrl-C quits
  python3 govwatch.py --interval 15   faster refresh
  python3 govwatch.py --once          print one frame and exit
  python3 govwatch.py --csv gov.csv   also append every refresh to a CSV file
  python3 govwatch.py --highlight fef74843   mark one proposal (hash prefix)
  python3 govwatch.py --zmq off       polling only (default: use the node's ZMQ feeds when set up)

Times are UTC; --utc-offset H adds a local clock next to it.

Keys
  Up / Down (k / j)   select another proposal; the table scrolls with the selection
  PgUp / PgDn         a page at a time;  Home / End: the first / last proposal
  Enter               everything about the selected proposal: payments, votes by node type,
                      results per period, the absY history and its latest votes;
                      Up / Down go to the next one, Enter again returns to the list
  p / n               the selected proposal: its votes by voting address with a Pareto chart / the
                      nodes that voted elsewhere lately but not on it; Left / Right: other proposals
  Space               the latest votes under the table: only those on the selected proposal (they
                      follow Up / Down), Space again: all of them
  Esc                 back to the list; there it clears the filter, then the sort and the selection
  Tab                 move the keys to the changes list, the latest votes, and back to the table;
                      in the changes Up / Down, PgUp / PgDn, Home / End scroll, Enter or Space
                      opens the list on the whole screen; in the latest votes they move the
                      cursor and Enter opens that vote in full (Up / Down: the next
                      vote, Enter again: back); Esc goes back
  c / v               open the changes seen this session / the latest votes on the whole screen
  b / B               the recent blocks / the superblocks on the whole screen, with the same keys
                      to sort and filter; numbers and dates also take > and < (gap>10 used<90)
  Left / Right        the proposal table and the lists on the whole screen: choose a column
  s / r               there: sort by the chosen column, again: reverse the order; without a chosen
                      one s takes the next column (a click on a column title sorts as well)
  =                   there: only the rows with the value under the cursor in the chosen column
                      (this voter, this proposal, this day...); the same again takes it back
  /                   there: type words to filter (absy>300, status:short); in the votes yes, no, abstain, return, evonode (evo, x4)
                      and masternode (mn, x1) match the vote and the node type, anything else a
                      part of the date, voter or proposal; with a chosen column the text is for that
                      column (voter:0bbf); Enter keeps the filter, Esc clears it
  a                   clear the alerts: a line with a sound when the --highlight proposal loses votes,
                      crosses the threshold or changes its place in the budget or the triggers, and
                      7 days, 3 days, 24, 6 and 1 hours before the cutoff (--no-bell: no sound)
  f                   fire a show
  h                   hide the lines at the bottom with the keys that work on the current screen, and
                      show them again (--hide-keys: start without them)
  Mouse               a click selects a proposal, a double click opens it, a click in the
                      details goes back, the wheel moves the selection; over the changes or the
                      latest votes the wheel scrolls that list and a click on its title opens it,
                      a click on a vote selects it and a double click opens it;
                      --no-mouse turns it off
                      (while it is on, hold Shift, or Option / Fn on a Mac, to select text)

Columns
  NEW     before a name: submitted in the last 7 days (--new-days D, 0 = no marks)
  absY    yes minus no, weighted (an evonode vote counts 4); this is what funds
  run     change of absY since the script started ("run since" in the header)
  poll    change of absY since the previous refresh
  1h/6h   weighted yes/no votes cast in the last 1 h / 6 h (scanned every 5 min)
  status  FUND       above the threshold and fits the budget
          nobudget   above the threshold, budget already used up
          short N    N more absY needed
          later      payment window starts after the next superblock
          ended      payment window ended before the next superblock
          IN-TRIG    named in the leading superblock trigger
          not-in-T   above the threshold but not in the leading trigger
  bar     absY against the funding threshold (the ┃ mark)
  48h     absY change over the last 48 h and its shape (per-row scale), rebuilt
          from the times of the current votes
"""
import argparse
import json
import random
import unicodedata
import math
import re
import os
import select
import shlex
import shutil
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
import traceback
from collections import deque

SPARK = "▁▂▃▄▅▆▇█"
ANSI = re.compile(r"\033\[[0-9;]*m")
FRESH_S = 300    # a vote or count change this new is drawn bright
RECENT_S = 900   # then normal; older votes in the list are dim
RATE_BUCKET_S = 600
RATE_BUCKETS = 18  # 3 h of 10-minute buckets in the vote-rate strip
ANIM_FRAMES = 14   # new-block animation: frames and seconds per frame
ANIM_STEP = 0.11
# fireworks: frames per event; the biggest event in a refresh sets the length
FX_FRAMES = {"block": 16, "cross": 24, "deadline": 32, "trigger": 32, "show": 40, "selected": 44, "superblock": 64, "c2pool": 96, "novote": 30}
SYNC = ("\033[?2026h", "\033[?2026l")     # a terminal that knows this mode shows the frame in one piece; others ignore it
FALL_FPS, FALL_ACC = 60, 18     # between the list and the details: ticks a second, ticks until a letter is at full speed
PILE_T, OUT_T, IN_T = 26, 7, 20     # the letters let go within this many ticks
SNAKE_RAMP = (118, 46, 40, 34, 28, 22)   # head to tail, 256 colours
SNAKE_A, SNAKE_B, SNAKE_C = 0.08, 0.80, 0.97   # view dims until A, the game runs until B, view is back by C
# 256-colour ramps, bright to dark: particles fade along them as they fall
RAMP = {"red": (196, 160, 124, 88, 52), "yellow": (226, 220, 178, 136, 94), "green": (46, 40, 34, 28, 22),
        "cyan": (51, 45, 37, 30, 23), "magenta": (201, 165, 129, 91, 54), "blue": (39, 33, 27, 25, 18),
        "white": (231, 253, 248, 243, 238)}
FX_COLS = ["red", "yellow", "green", "cyan", "magenta", "blue"]
SGR = re.compile(r"\033\[([0-9;]*)m")
# 3-row digits for the milestone panel
BIG = {"0": ("┏━┓", "┃ ┃", "┗━┛"), "1": (" ┓ ", " ┃ ", " ┻ "), "2": ("┏━┓", "┏━┛", "┗━━"),
       "3": ("┏━┓", " ━┫", "┗━┛"), "4": ("┓ ┓", "┗━┫", "  ┛"), "5": ("┏━━", "┗━┓", "┗━┛"),
       "6": ("┏━━", "┣━┓", "┗━┛"), "7": ("━━┓", "  ┃", "  ┛"), "8": ("┏━┓", "┣━┫", "┗━┛"),
       "9": ("┏━┓", "┗━┫", "┗━┛"), ":": (" ", "╻", "╹"), "/": ("  ╱", " ╱ ", "╱  "),
       "-": ("   ", "━━━", "   "), " ": (" ", " ", " ")}
TARGET_SPACING = 157.2  # Dash Core estimates superblock times with 2.62 minutes a block
SB_FUDGE = 7200       # and accepts a superblock up to 2 h outside a proposal's payment window
SB_HISTORY = 60       # past superblocks looked up at most, to count the payments of long proposals
SLOW_S = 10           # a node that takes longer than this to answer is mentioned on the screen
TREND_H = 48          # hours of history in the trend column
TREND_N = 12          # points in the trend column
DOUBLE_S = 0.45       # two clicks on a row within this time are a double click
LISTS = ("changes", "votes")      # the two lists under the table that scroll and open on the whole screen
VIEWS = LISTS + ("blocks", "superblocks")      # and those that only have the whole screen
SHEETS = ("votes", "blocks", "superblocks")    # those with columns to sort and filter by
SUPERBLOCKS = 36      # past superblocks in their list: about three years
WHEEL_STEP = 3        # list lines a wheel notch scrolls
NODE_INFO_S = 600     # masternode list json (types, payments, PoSe score) is read again after this many seconds
ACTIVE_DAYS = 45      # a node that voted on anything in this time is likely to vote again
HISTORY = "~/.local/share/govwatch/votes.jsonl"
NOT_VOTES = ("RETURN", "LOST")      # lines among the latest votes that are not a current vote
LOST_WHY = {"left": ("left the list", "left the list"), "key": ("changed its voting key", "changed their voting keys"),
            "node": ("is still on the list, but the vote is gone", "are still on the list, but the votes are gone")}
CUTOFF_H = (168, 72, 24, 6, 1)      # hours before the cutoff that raise an alert
FORECAST_MIN = 5      # fewer comparable proposals than this make no forecast
NODE_FIELDS = ("proTxHash", "pospenaltyscore", "lastpaidblock", "lastpaidtime", "payee", "votingaddress")


def parse_args():
    ap = argparse.ArgumentParser(description="Live view of Dash governance proposals and votes (read-only).")
    ap.add_argument("--interval", type=int, default=30, help="seconds between refreshes (default 30)")
    ap.add_argument("--tempo-every", type=int, default=300,
                    help="seconds between vote-time scans for the 1h/6h columns (default 300)")
    ap.add_argument("--highlight", default="", help="hash prefix of a proposal to highlight, e.g. fef74843")
    ap.add_argument("--utc-offset", type=float, default=0.0,
                    help="hours added to UTC for a local clock (default 0 = UTC only; keep 0 for screenshots and streams)")
    ap.add_argument("--cli", default="dash-cli", help="dash-cli command, e.g. \"dash-cli -datadir=/data\"")
    ap.add_argument("--rows", type=int, default=0, help="max proposal rows (default: fit the terminal)")
    ap.add_argument("--blocks", type=int, default=576, metavar="N",
                    help="blocks in the list of recent blocks (default 576, about a day); read when the list is opened")
    ap.add_argument("--new-days", type=float, default=7.0, metavar="D",
                    help="mark proposals submitted in the last D days with NEW (default 7, 0 = no marks)")
    ap.add_argument("--csv", default="", help="append every refresh to this CSV file")
    ap.add_argument("--history", default="", metavar="FILE",
                    help="add every vote seen to this file and use it for the forecast (default: %s when it exists; off: no file)" % HISTORY)
    ap.add_argument("--record", action="store_true",
                    help="scan the votes once, add the new ones to the history file (made when missing) and exit; for a timer")
    ap.add_argument("--once", action="store_true", help="print one frame and exit")
    ap.add_argument("--no-color", action="store_true", help="plain text without colours")
    ap.add_argument("--color", action="store_true", help="colours even when the output is not a terminal")
    ap.add_argument("--frames", action="store_true", help="for a video feed: plain frames, each ended by a form feed")
    ap.add_argument("--no-mouse", action="store_true", help="leave the mouse to the terminal (plain text selection)")
    ap.add_argument("--no-anim", action="store_true", help="no new-block animation or fireworks")
    ap.add_argument("--hide-keys", action="store_true", help="start without the lines that show the keys; h brings them back")
    ap.add_argument("--no-bell", action="store_true", help="alerts without the sound of the terminal")
    ap.add_argument("--demo-alert", action="store_true", help="raise a test alert at start, to hear the sound")
    ap.add_argument("--demo-anim", dest="demo_fx", action="store_const", const="sizes",
                    help="play a small, a big and the biggest show once at start (same as --demo-fx sizes)")
    ap.add_argument("--demo-novote", default="", metavar="TEXT",
                    help="in the demo, the No-vote pac-man runs on the first proposal whose name contains TEXT")
    ap.add_argument("--demo-cross", default="", metavar="TEXT",
                    help="in the demo, the threshold shows run on the proposals whose names contain TEXT")
    ap.add_argument("--demo-miner", default="", metavar="TAG",
                    help="in the demo, show TAG as the miner of the newest block and the last superblock (simulated)")
    ap.add_argument("--demo-fx", choices=["block", "novote", "cross", "selected", "trigger", "deadline", "superblock", "c2pool", "show", "sizes", "all"],
                    help="play this event's fireworks once at start (all = each in turn), then run normally")
    ap.add_argument("--zmq", default="auto",
                    help="auto (default): ask the node (getzmqnotifications) for its block and governance feeds; "
                         "off: polling only; or tcp://HOST:PORT[,...] to subscribe there")
    args = ap.parse_args()
    for name in ("interval", "tempo_every"):
        if getattr(args, name) < 1:
            ap.error("--%s needs at least 1 second" % name.replace("_", "-"))
    if args.record and args.history == "off":
        ap.error("--record needs a history file")
    if not 1 <= args.blocks <= 20000:
        ap.error("--blocks needs a number from 1 to 20000")
    if args.rows < 0:
        ap.error("--rows can't be negative")
    if not 0 <= args.new_days < float("inf"):
        ap.error("--new-days needs a number of days, 0 or more")
    args.highlight = args.highlight.lower()
    if args.zmq not in ("auto", "off") and not all(re.fullmatch(r"(tcp://)?[^/]+:\d+", a.strip()) for a in args.zmq.split(",")):
        ap.error("--zmq takes auto, off or tcp://HOST:PORT[,...]")
    return args


class Rpc:
    """dash-cli. The caller holds `lock` (if there is one); it is free for the others while the node works."""

    def __init__(self, cmd, lock=None):
        self.cmd, self.lock = shlex.split(cmd), lock
        self.since = None       # when the request the node is working on was sent

    def __call__(self, *a):
        args = [str(x) for x in a]
        self.since = time.time()
        if self.lock:
            self.lock.release()
        try:        # no stdin: ssh in --cli would take key presses from the terminal
            r = subprocess.run(self.cmd + args, stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", errors="replace", timeout=90)
        except subprocess.TimeoutExpired:
            raise RuntimeError("%s: no answer in 90 s" % " ".join(args)) from None
        finally:
            self.since = None
            if self.lock:
                self.lock.acquire()
        if r.returncode != 0:
            raise RuntimeError("%s: %s" % (" ".join(args), one_line(r.stderr or r.stdout)[:160]))
        s = r.stdout.strip()
        try:
            return json.loads(s)
        except ValueError:
            return s


ZMQ_TOPICS = ("hashblock", "rawblock", "hashgovernancevote", "rawgovernancevote",
              "hashgovernanceobject", "rawgovernanceobject")


class ZmqSub(threading.Thread):
    """Minimal ZMQ SUB client (ZMTP 3.0, NULL security) on the standard library.

    Dash Core publishes multipart messages [topic, body, sequence]; only the topic is used
    here, as a cue to refresh now instead of waiting for the next poll. Reconnects forever.
    """

    def __init__(self, address, topics, on_topic):
        super().__init__(daemon=True)
        self.address, self.topics, self.on_topic = address, topics, on_topic
        self.state = "connecting"

    def run(self):
        while True:
            try:
                self.session()
            except (OSError, ValueError, struct.error):
                pass
            self.state = "retrying"
            time.sleep(10)

    def session(self):
        hostport = self.address.split("://", 1)[-1]
        host, port = hostport.rsplit(":", 1)
        host = host.strip("[]")
        if host in ("*", "0.0.0.0", ""):
            host = "127.0.0.1"
        sock = socket.create_connection((host, int(port)), timeout=15)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            # greeting: signature, version 3.0, mechanism NULL, as-server 0, filler
            sock.sendall(b"\xff" + b"\x00" * 8 + b"\x7f" + b"\x03\x00" + b"NULL".ljust(20, b"\x00") + b"\x00" * 32)
            peer = self.recv_exact(sock, 64)
            if peer[0] != 0xFF or peer[9] != 0x7F or peer[10] < 3:
                raise ValueError("not a ZMTP 3 peer")
            self.send_frame(sock, b"\x05READY" + b"\x0bSocket-Type" + struct.pack(">I", 3) + b"SUB", command=True)
            flags, body = self.recv_frame(sock)
            if not flags & 0x04 or body[1:6] != b"READY":
                raise ValueError("no READY from the publisher")
            for t in self.topics:
                self.send_frame(sock, b"\x01" + t.encode())
            sock.settimeout(None)
            self.state = "live"
            parts = []
            while True:
                flags, body = self.recv_frame(sock)
                if flags & 0x04:
                    continue  # command frame (e.g. a heartbeat), not a message
                parts.append(body)
                if not flags & 0x01:
                    self.on_topic(parts[0].decode("ascii", "replace"))
                    parts = []
        finally:
            sock.close()

    @staticmethod
    def recv_exact(sock, n):
        buf = b""
        while len(buf) < n:
            chunk = sock.recv(n - len(buf))
            if not chunk:
                raise OSError("connection closed")
            buf += chunk
        return buf

    def recv_frame(self, sock):
        flags = self.recv_exact(sock, 1)[0]
        size = struct.unpack(">Q", self.recv_exact(sock, 8))[0] if flags & 0x02 else self.recv_exact(sock, 1)[0]
        if size > 64 << 20:
            raise ValueError("frame too large")
        return flags, self.recv_exact(sock, size)

    @staticmethod
    def send_frame(sock, body, command=False):
        flags = 0x04 if command else 0x00
        if len(body) > 255:
            sock.sendall(bytes([flags | 0x02]) + struct.pack(">Q", len(body)) + body)
        else:
            sock.sendall(bytes([flags, len(body)]) + body)


def start_zmq(args, rpc, on_topic):
    """Return the subscriber threads (empty when ZMQ is off or the node has no matching feed)."""
    if args.zmq == "off" or args.once:
        return []
    feeds = {}  # address -> topics
    if args.zmq == "auto":
        try:
            notes = rpc("getzmqnotifications") or []
        except (RuntimeError, subprocess.TimeoutExpired):
            notes = []
        for n in notes if isinstance(notes, list) else []:
            topic = str(n.get("type", ""))[3:]  # "pubhashblock" -> "hashblock"
            if topic in ZMQ_TOPICS and str(n.get("address", "")).startswith("tcp://"):
                feeds.setdefault(n["address"], []).append(topic)
    else:
        for a in args.zmq.split(","):
            feeds[a.strip()] = list(ZMQ_TOPICS)
    subs = [ZmqSub(a, t, on_topic) for a, t in feeds.items()]
    for z in subs:
        z.start()
    return subs


# The highlighted proposal in "epic" purple: 256-colour SGR codes on a terminal, basic magenta in the stream feed.
EPIC = {"row": "48;5;54", "text": "1;38;5;231", "fill": "38;5;177", "track": "38;5;135", "thr": "1;38;5;220",
        "trend": "38;5;183", "ok": "1;38;5;120", "warn": "1;38;5;220", "name": "1;38;5;177"}


class Paint:
    CODES = {"b": "1", "dim": "2", "red": "31", "green": "32", "yellow": "33",
             "blue": "34", "magenta": "35", "cyan": "36", "white": "37", "rev": "7"}

    def __init__(self, on):
        self.on = on

    def __call__(self, text, *styles):
        if not self.on or not styles or not text:
            return text
        return "\033[%sm%s\033[0m" % (";".join(self.CODES.get(s, s) for s in styles), text)   # a raw SGR code passes as is


KNOWN_TAGS = (("七彩神仙鱼", "F2Pool"), ("\U0001F41F", "F2Pool"))   # F2Pool signs in Chinese ("discus fish") and with a fish


SLASHED = re.compile(r"/[A-Za-z][\w.+-]{3,}/")         # /Pool/
SHORT_TAGS = ("OSMA",)       # too short to tell from random bytes by the rules below


def ascii_tag(w):
    """The tag in a run of ASCII text, without the random bytes that happen to be letters beside it; "" when it has none."""
    m = SLASHED.search(w)
    if m:
        w = w[m.start():]
        end = w.rfind("/") + 1
        return w[:end] + (re.match(r"(-\w+)?", w[end:]).group())        # /Mining-Dutch/-PPS
    w = w[max(0, w.find("Mined by ")):]
    core = w.replace(" ", "")
    letters = sum(c.isalpha() for c in core)
    if "/" in w or " " in w:                                     # tag-like: Mined by X
        ok = len(core) >= 4 and letters >= 3 and letters * 3 >= len(core)
    else:                                                         # a bare word such as cyberpool.io
        ok = len(core) >= 8 and re.fullmatch(r"[A-Za-z0-9._-]+", core) and letters * 2 >= len(core)
    return w if ok else ""


def coinbase_tag(script_hex):
    """Readable text in a coinbase script, UTF-8 aware: pool tags such as /ViaBTC/ or 七彩神仙鱼 (F2Pool)."""
    try:
        b = bytes.fromhex(script_hex)
    except ValueError:
        return ""
    if b and 1 <= b[0] <= 75:          # skip the block height push
        b = b[1 + b[0]:]
    mm = b.find(b"\xfa\xbemm")        # merged-mining commitment: marker, 32-byte hash, size, nonce
    if mm >= 0:
        b = b[:mm] + b[mm + 44:]
    text = b.decode("utf-8", "replace")
    words, emoji = [], ""
    for run in re.split("[\x00-\x1f\x7f\ufffd]+", text):
        w = re.sub(r"[;,]+$", "", re.sub(r"^[^\w/]+", "", run.strip()))   # no stray punctuation at the ends
        core = w.replace(" ", "")
        if not core:
            continue
        if all(ord(c) < 128 for c in core):
            words.append(ascii_tag(w))
        elif len(core) == 1 and ord(core) >= 0x1F000:
            emoji = core                                                  # a lone emoji signature
        else:                                                             # a word in another script, e.g. 七彩神仙鱼
            wide = [c for c in core if ord(c) >= 128 and c.isalpha()]
            scripts = {unicodedata.name(c, "?").split()[0] for c in wide}
            if (len(wide) >= 3 and len(scripts) == 1
                    and all(c.isalpha() or c in "/-_.:" or ord(c) >= 0x1F000 for c in core)):
                words.append(w)
            else:                                                         # random bytes beside a tag can make up a letter: look between them
                words += [m.group() + re.match(r"(-\w+)?", w[m.end():]).group() for m in [SLASHED.search(w)] if m] or \
                         [m.group() for m in [re.search(r"Mined by \w+", w)] if m]
    words = [w for w in words if w]
    if any(SLASHED.search(w) for w in words):
        words = [w for w in words if len(w) > 5]                          # "/IRf" beside a real tag is chance
    tag = " ".join(words)
    tag = next((x for x in SHORT_TAGS if tag.startswith(x) or not tag and x in text), tag)
    tag = tag or next((sig for sig, _ in KNOWN_TAGS if len(sig) > 1 and sig in text), "")
    for sig, name in KNOWN_TAGS:
        if sig in tag or sig == emoji:
            tag = (name + " " + tag).strip() if name not in tag else tag
            break
    return tag[:60]


def tag_text(st, tag):
    """The tag as shown after "mined by"; the stream font has no CJK glyphs, so only ASCII is kept there."""
    tag = re.sub(r"(?i)^mined by\s+(?=\S)", "", tag) if tag else tag
    if not st.ascii_tags or not tag:
        return tag
    return " ".join("".join(c for c in tag if ord(c) < 128 or c == "…").split()) or tag.encode("ascii", "replace").decode()


def block_miner(rpc, st, height):
    """Coinbase text of the block at a height (or its first payout address when it has none), cached; '?' when it can't be read."""
    if height in st.miners:
        return st.miners[height]
    try:
        bh = rpc("getblockhash", height)
        cb = rpc("getblock", bh, 1)["tx"][0]
        tx = rpc("getrawtransaction", cb, 1, bh)
        tag = coinbase_tag(tx["vin"][0].get("coinbase", ""))
        if not tag:                    # no text: name the first payout address instead
            for o in tx["vout"]:
                spk = o.get("scriptPubKey", {})
                a = spk.get("address") or (spk.get("addresses") or [""])[0]
                if a and o.get("value", 0) > 0:
                    tag = "untagged, pays %s…%s" % (a[:6], a[-4:])
                    break
    except Exception:
        return "?"
    if len(st.miners) > 64:
        st.miners.clear()
    st.miners[height] = tag
    return tag


POOLS = (("c2pool", "c2pool"), ("p2pool", "P2Pool"), ("viabtc", "ViaBTC"), ("antpool", "AntPool"), ("f2pool", "F2Pool"),
         ("mining-dutch", "Mining-Dutch"), ("cyberpool", "CyberPool"), ("osma", "OSMA"))


def pool_of(tag):
    """The pool named in a coinbase text; many carry the name of the worker as well."""
    low = tag.lower()
    known = next((name for part, name in POOLS if part in low), None)
    if known:
        return known
    if low.startswith("untagged, pays "):                # no text at all: the address tells these miners apart
        a = tag[15:]
        return a[:6] + "…" + a[-4:] if len(a) > 12 else a
    if not tag.strip():
        return "untagged"
    m = re.search(r"/([^/]+)/", tag)
    return (m.group(1) if m else tag).strip() or "untagged"


P2POOL_DONATION = "76a91420cb5c22b1e4d5947e5c112c7696b51ad9af3c6188ac"


def output_kind(script):
    """What a coinbase output is by its script (hex) alone; "" for one that pays an address."""
    if script == "6a":
        return "Platform credit pool"
    if script.startswith("6a28") and len(script) == 84:  # 32 bytes of hash and 8 of nonce, in every p2pool and c2pool block
        return "share chain reference (p2pool), no payout"
    if script.startswith("6a"):
        return "data, no payout"
    return "P2Pool donation" if script == P2POOL_DONATION else ""


def read_block(rpc, height):
    """A block for the list: (time, height, pool, "", hash, the rest); the gaps come in block_items()."""
    bh = rpc("getblockhash", height)
    b = rpc("getblock", bh, 1)
    tx = rpc("getrawtransaction", b["tx"][0], 1, bh)
    fees = rpc("getblockstats", height)                 # no list of fields: its quotes would not survive a --cli over ssh
    outs = []
    for o in tx["vout"]:
        spk = o.get("scriptPubKey", {})
        outs.append((clean(spk.get("address") or (spk.get("addresses") or [""])[0]), float(o["value"]), output_kind(spk.get("hex", ""))))
    tag = clean(coinbase_tag(tx["vin"][0].get("coinbase", "")))
    if not tag:
        tag = "untagged, pays %s" % next((a for a, v, _ in outs if a and v > 0), "nobody")
    return (int(b["time"]), height, pool_of(tag), "", clean(b["hash"]),
            dict(miner=tag, txs=int(b["nTx"]), size=int(b["size"]), fees=int(fees["totalfee"]) / 1e8, subsidy=int(fees["subsidy"]) / 1e8, gap=0, again=None,
                 lock="yes" if b.get("chainlock") else "no", prev=clean(b.get("previousblockhash", "")), difficulty=float(b["difficulty"]), outs=outs))


def read_superblock(rpc, height):
    """The same with the money: what the coinbase pays above the block reward and the fees went to proposals."""
    b = read_block(rpc, height)
    d, budget = b[5], float(rpc("getsuperblockbudget", height))
    sat = [int(round(v * 1e8)) for _, v, _ in d["outs"]]
    paid = sum(sat) - int(round((d["subsidy"] + d["fees"]) * 1e8))
    part = [x for x in sat if x and x % 1000000 == 0]            # proposals ask for whole hundredths, rewards hardly ever are
    count = len(part) if sum(part) == paid else -1               # -1: can't tell which outputs they are
    d.update(paid=paid / 1e8, budget=budget, count=count, used=100.0 * paid / 1e8 / budget if budget else 0.0, unused=budget - paid / 1e8)
    return b


TX_TYPES = {1: "node registration", 2: "node service update", 3: "node owner update", 4: "node revocation", 5: "coinbase",
            6: "quorum commitment", 7: "fork signal", 8: "Platform deposit", 9: "Platform withdrawal"}
MIXED = (1000010000, 100001000, 10000100, 1000010, 100001)      # the CoinJoin denominations in duffs


def tx_kind(tx):
    """What a transaction does, from its type; a plain one with as many inputs as outputs, all of one denomination, is CoinJoin."""
    kind = int(tx.get("type", 0))
    if kind:
        return TX_TYPES.get(kind, "type %d" % kind)
    outs = {int(round(float(o["value"]) * 1e8)) for o in tx["vout"]}
    if len(tx["vout"]) > 2 and len(tx["vin"]) == len(tx["vout"]) and len(outs) == 1 and outs <= set(MIXED):
        return "CoinJoin mixing"
    return "payment"


def read_txs(rpc, block_hash):
    """The transactions of a block and who its coinbase pays as masternode:
    ([(txid, kind, bytes, inputs, outputs, DASH out, fee, InstantSend lock)...], {(address, duffs)}, proTxHash)."""
    out = []
    for tx in rpc("getblock", block_hash, 2)["tx"]:
        out.append((clean(tx["txid"]), tx_kind(tx), int(tx["size"]), len(tx["vin"]), len(tx["vout"]),
                    sum(float(o["value"]) for o in tx["vout"]), float(tx.get("fee") or 0), bool(tx.get("instantlock_internal"))))
    payees, protx = set(), ""
    try:
        for m in rpc("masternode", "payments", block_hash)[0]["masternodes"]:
            protx = clean(m.get("proTxHash", ""))
            payees |= {(clean(x["address"]), int(x["amount"])) for x in m["payees"]}
    except (RuntimeError, KeyError, IndexError, TypeError, ValueError):
        pass                                             # the outputs stay without that name
    return out, payees, protx


def read_sheet(rpc, st, name, tip, depth, cycle, told, wanted=lambda: True):
    """Read what is missing of the blocks or superblocks, newest first; `told` is called now and then to show them.

    A block whose child names another parent was replaced: it is read again. Stops when the list is not `wanted` any more
    and returns False; what was read stays, and the next call goes on from there.
    """
    store, step = (st.blocks, 1) if name == "blocks" else (st.sblocks, cycle)
    want = [h for h in range(tip, tip - step * (depth + (step == 1)), -step) if h > 0]
    child = None
    for i, h in enumerate(want):
        b = store.get(h)
        stale = b is None or (step == 1 and child and child[5]["prev"] != b[4]) or (b[5]["lock"] == "no" and i < 6)
        if stale:
            if not wanted():
                st.block_note = ""
                return False
            store[h] = b = read_block(rpc, h) if step == 1 else read_superblock(rpc, h)
        child = b
        if stale and i % 12 == 11:
            st.block_note = "reading %d of %d" % (i + 1, len(want))
            block_items(st, name, want)
            told()
    for h in [h for h in store if h not in set(want)]:
        del store[h]
    st.block_note = ""
    block_items(st, name, want)
    told()
    return True


def block_items(st, name, want):
    """Put the lines of a block list together; a block needs the one before it for the gap.

    `again` is (seconds, blocks) since the block before of the same pool, None when the list has none.
    """
    store, out, last = st.blocks if name == "blocks" else st.sblocks, [], {}
    for h in reversed(want):
        b = store.get(h)
        if name != "blocks":
            out += [b] if b else []
            continue
        if b is None:
            last = {}                                    # a hole: a block of any pool may be in there
            continue
        if h - 1 in store:
            t, at = last.get(b[2], (0, 0))
            out.append(b[:5] + (dict(b[5], gap=b[0] - store[h - 1][0], again=(b[0] - t, h - at) if at else None),))
        last[b[2]] = b[0], h
    st.sheet_items[name] = out[::-1]


def gap_text(sec):
    """1m45s, from an hour on 2h05m."""
    a, b, units = (abs(sec) // 60, abs(sec) % 60, "ms") if abs(sec) < 3600 else (abs(sec) // 3600, abs(sec) % 3600 // 60, "hm")
    return "%s%d%s%02d%s" % ("-" if sec < 0 else "", a, units[0], b, units[1])


def superblock_payouts(rpc, st, height):
    """What the coinbase of a mined superblock paid: {(address, amount): times}, cached. None when it can't be read."""
    if height not in st.payouts:
        try:
            bh = rpc("getblockhash", height)
            tx = rpc("getrawtransaction", rpc("getblock", bh, 1)["tx"][0], 1, bh)
            paid = {}
            for o in tx["vout"]:
                spk = o.get("scriptPubKey", {})
                key = (clean(spk.get("address") or (spk.get("addresses") or [""])[0]), round(float(o["value"]), 8))
                paid[key] = paid.get(key, 0) + 1
        except (RuntimeError, OSError, subprocess.TimeoutExpired, KeyError, IndexError, TypeError, ValueError):
            return None                                  # asked again at the next scan
        st.payouts[height] = paid
    return st.payouts[height]


def payments(st, rows, r):
    """The payments of a proposal, oldest first: (number, time, what became of it), a time to come is an estimate.

    A mined superblock "paid" it when its coinbase has an output with the address and amount of the proposal, and
    "missed" it when not. "unclear": there are fewer such outputs than listed proposals that ask for exactly the same.
    "?": not looked up yet.
    """
    out, ask = [], (r["addr"], round(r["amount"], 8))
    for height, t in r["past"]:
        paid = st.payouts.get(height)
        if paid is None:
            what = "?"
        elif not paid.get(ask):
            what = "missed"
        else:
            same = sum(1 for x in rows if (x["addr"], round(x["amount"], 8)) == ask and any(h == height for h, _ in x["past"]))
            what = "paid" if paid[ask] >= same else "unclear"
        out.append((len(out) + 1, t, what))
    for t, is_next in r["coming"]:
        out.append((len(out) + 1, t, "next" if is_next else "to come"))
    return out


def sheet(st):
    """Which of the SHEETS (or "table", the proposals) the keys and the drawing are about."""
    return st.at if st.at else st.expand if st.expand in SHEETS else "votes"


class on_table:
    """with on_table(st): the sort, filter and column of the proposal table instead of those of the lists."""
    def __init__(self, st):
        self.st = st

    def __enter__(self):
        self.was, self.st.at = self.st.at, "table"

    def __exit__(self, *_):
        self.st.at = self.was


def per_sheet(name):
    """A State attribute that every one of the SHEETS has for itself."""
    return property(lambda st: st.sheets[sheet(st)][name], lambda st, v: st.sheets[sheet(st)].__setitem__(name, v))


class State:
    at = None                           # see on_table
    vsel = per_sheet("vsel")            # key (vote hash, RETURN key, block hash) of the selected line
    vitem = per_sheet("vitem")          # that line, kept for when it is replaced
    vsort = per_sheet("vsort")          # the column a list on the whole screen is sorted by, and is its order reversed
    vfilter = per_sheet("vfilter")      # the words a line must match
    vcol = per_sheet("vcol")            # the column chosen with Left / Right
    vcache = per_sheet("vcache")        # (what the last sorted and filtered list was made from, the list)

    def __init__(self):
        self.first = {}       # hash -> absY at start
        self.prev = None      # hash -> (yes, no, abstain, absY) at the previous refresh
        self.hist = {}        # hash -> deque of absY per refresh
        self.names = {}
        self.events = deque(maxlen=300)
        self.tempo = {}       # hash -> (y1, n1, y6, n6, last_vote_time)
        self.tempo_tot = None
        self.moves = {}       # hash -> [(time, change of absY)...], oldest first; they add up to absY, see set_moves()
        self.trend = {}       # hash -> absY rebuilt from them over the last TREND_H hours
        self.votes = {}       # hash -> every current funding vote, oldest first: (time, outcome, weight, voter, vote hash)
        self.nodes = None     # enabled (masternodes, evonodes)
        self.recent = []      # (time, hash, outcome, weight, vote hash, voter) of every current vote, newest first,
                              # and the RETURN and LOST lines among them
        self.returns = deque(maxlen=500)  # (time seen, "", "RETURN", weight, key, outpoint, proposals it has votes on)
        self.tempo_at = 0.0
        self.bt = TARGET_SPACING      # average block time over the last 48 blocks
        self.bt_day = TARGET_SPACING  # average over the last 576 blocks (about a day)
        self.bt_h = None
        self.prev_trig = {}   # trigger hash -> absY
        self.last = None
        self.seen = {}        # vote hash -> time this script first saw it (0 = already there at start)
        self.pulse = {}       # proposal hash -> time its yes/no/abstain counts last changed
        self.rate = []        # weighted votes per 10-minute bucket, oldest first
        self.scanned = False
        self.anim = None      # new-block animation phase 0..1, None when idle
        self.miners = {}      # height -> coinbase text
        self.sb_times = {}    # height -> time of a mined superblock
        self.payouts = {}     # its height -> {(address, amount): times} its coinbase paid
        self.note = ""        # a hint about --highlight, shown in the footer
        self.skip = False     # Esc ends the running show
        self.ascii_tags = False
        self.blk_miner = None  # (height, text) of the newest block
        self.sb_miner = None   # (height, text) of the last superblock, kept until the next one
        self.fx_queue = []    # pending event lists: [("block", h), ("cross", hash), ...]
        self.fx_kinds = None  # events of the animation now playing
        self.fx_plan = None
        self.fx_label = None
        self.rowpos = {}      # proposal hash -> (screen row, threshold column) from the last render
        self.zmq = []         # the subscriber threads
        self.highlight = ""   # the selected proposal: from --highlight, or picked with the keys
        self.home = ""        # the --highlight proposal, where Esc returns
        self.nav = False      # the keys moved the selection: the table is a scrolling window
        self.top = 0          # first row of that window
        self.page = 10        # rows in it at the last render
        self.keys = False     # the arrow keys work here (the key bar shows them)
        self.mouse = False    # and the mouse
        self.detail = False   # Enter opened the selected proposal in place of the table
        self.lines = {}       # screen row -> proposal hash in the table drawn last, for the mouse
        self.clicked = (None, 0.0)   # (hash, time) of the last click on a row
        self.view = False     # the last frame showed the details
        self.fx_256 = False   # 256-colour fireworks on a terminal; the stream feed keeps the basic colours
        self.prev_status = {}
        self.mn_status = None  # collateral outpoint -> status of every masternode and evonode at the last refresh
        self.mn_type = {}     # collateral outpoint -> "evonode" or "masternode"
        self.focus = "table"  # where the arrow keys go: the table, or one of the LISTS under it
        self.expand = None    # one of the LISTS shown on the whole screen in place of the table
        self.sheets = {n: dict(vsel=None, vitem=None, vsort=("time", False), vfilter="", vcol=None, vcache=None) for n in SHEETS}
        self.sheets["table"] = dict(self.sheets["votes"], vsort=("rank", False))
        self.table_at = {}    # table column on screen -> where it starts
        self.table_from = []  # the proposals the table is made from, by absY
        self.blocks = {}      # height -> a line of the block list, see read_block()
        self.sblocks = {}     # the same for the superblocks, see read_superblock()
        self.sheet_items = {"blocks": [], "superblocks": []}       # their lines, newest first
        self.txs = {}         # block hash -> what read_txs() found in it, for the blocks opened lately
        self.btop, self.bpage, self.brows = 0, 1, 0      # the opened block: first line shown, lines per page, lines in all
        self.block_note = ""  # what is still being read, or why it can't be
        self.bare = False     # the lines with the keys are hidden
        self.alerts = []      # (time, text, colour) until the a key clears them
        self.ring = False     # an alert that has not sounded yet
        self.watch = None     # the --highlight proposal at the last poll: (absY, threshold, status)
        self.cut_left = None  # (superblock, hours to the cutoff) at the last poll
        self.scroll = {n: 0 for n in VIEWS}       # first item shown of each list (0 = the newest)
        self.anchor = {n: None for n in VIEWS}    # the item at the top of a scrolled list: it stays there when newer ones come
        self.boxes = {}       # list -> (title row, first item row, items shown, items in all) on the last frame
        self.vdetail = False  # Enter opened the selected vote or block in full
        self.who = None       # the page about the voters of the selected proposal: "votes" by address, or the "silent" ones
        self.who_from = False # was it opened from the details?
        self.wtop, self.wpage, self.wrows = 0, 1, 0      # its first line shown, lines per page, lines in all
        self.wcache = {}      # what was worked out for a proposal from the last scan
        self.hist_path = None # the history file, if there is one
        self.old_votes = {}   # short vote hash -> (time, short proposal hash, outcome, weight, short voter), from that file
        self.old_props = {}   # short hash -> (created, start, end)
        self.cuts = {}        # height of a past trigger cutoff -> its time
        self.lost = {}        # short hash of a vote that the node dropped -> (time seen, why: a key of LOST_WHY)
        self.old_lost = []    # those that the history file knew at the start
        self.voting = {}      # short outpoint of a voter -> its voting address when last seen
        self.scan_ok = set()  # the proposals whose votes the last scan could read
        self.last_run = None  # what the screen showed when it last ran: time, threshold, proposals and nodes
        self.since = None     # its time, while the changes since then are in the list
        self.vone = False     # the list under the table shows only the votes on the selected proposal
        self.vauto = None     # the filter that the whole screen got from that
        self.typing = False   # the keys go into the filter
        self.vhead = None     # screen row of the column titles drawn last
        self.utc_offset = 0.0
        self.vote_rows = {}   # screen row -> vote key in the latest votes list drawn last, for the mouse
        self.node_info = {}   # collateral outpoint -> what masternode list json says about the node
        self.node_info_at = 0.0


def hm(ts, off):
    return time.strftime("%H:%M", time.gmtime(ts + off * 3600))


def hms(ts, off):
    return time.strftime("%H:%M:%S", time.gmtime(ts + off * 3600))


def dur(sec):
    return "%.1f h" % (sec / 3600.0) if sec >= 3600 else "%d min" % max(0, sec // 60)


def ago(sec):
    return "%d days" % round(sec / 86400.0) if sec >= 172800 else dur(sec)


def clean(s):
    """Text from a proposal, without control characters that a terminal would act on."""
    return "".join(ch for ch in str(s) if ch.isprintable())


def one_line(s):
    """The same for a message of several lines, such as the errors of dash-cli."""
    return " ".join(clean(" ".join(str(s).split())).split())


def signed(n):
    return "%+d" % n if n else "·"


def yn(y, n):
    return "%d/%d" % (y, n) if (y or n) else "·"


def trunc(s, n):
    return s if len(s) <= n else s[:max(0, n - 1)] + "…"


def spark(vals, width, min_range=4):
    vals = list(vals)[-width:]
    if width <= 0 or len(vals) < 2:
        return ""
    lo, hi = min(vals), max(vals)
    if hi - lo < min_range:  # a change of a vote or two is not a shape
        return "─" * len(vals)
    return "".join(SPARK[int((v - lo) * (len(SPARK) - 1) / (hi - lo))] for v in vals)


def bar(v, thr, scale, w):
    if w <= 0:
        return ""
    fill = int(round(v / scale * w)) if v > 0 else 0
    fill = max(0, min(w, fill))
    cells = ["▓"] * fill + ["░"] * (w - fill)
    tpos = min(w - 1, int(round(thr / scale * w)))
    if fill <= tpos:
        cells[tpos] = "┃"
    return "".join(cells)


def wide(ch):
    """Does a terminal draw this character two columns wide? (Chinese, Japanese and Korean text, emoji)"""
    return ch >= "\u2e80" and unicodedata.east_asian_width(ch) in "WF"


def width(text):
    return len(text) + sum(1 for ch in text if wide(ch))


def clip_ansi(line, n):
    """Cut a coloured line to n columns, with … where text is lost, keeping its escape codes balanced."""
    text = ANSI.sub("", line)
    if width(text) <= n:
        return line
    mark = "…" if n > 0 and width(text.rstrip()) > n else ""
    out, left, pos = [], max(0, n - len(mark)), 0
    for m in list(ANSI.finditer(line)) + [None]:
        for ch in line[pos:m.start() if m else len(line)]:
            if left is None:
                break
            left -= 2 if wide(ch) else 1
            if left < 0:
                left = None
                out.append(mark)
                break
            out.append(ch)
        if m:
            out.append(m.group(0))
            pos = m.end()
    return "".join(out) + "\033[0m"


def layout(W):
    """Columns for a width: drop the trend, then poll and 1h/6h, before names get shorter.

    Returns (name width, 1h/6h columns, poll column, trend width).
    """
    base = 4 + 48 + 11 + 1 + 20           # number columns, status, room for a 20-cell bar
    name_w, tempo, poll, spark = 26, True, True, TREND_N + 5
    if W < 100:                           # compact layout for narrow terminals
        return (18 if W >= 72 else 12), False, False, 0
    if base + name_w + 18 + spark + 1 > W:
        spark = 0
    if base + name_w + (18 if tempo else 0) > W:
        tempo = poll = False
    if base - 6 + name_w > W:
        name_w = max(12, W - (base - 6))
    return name_w, tempo, poll, spark


def plain(s):
    return ANSI.sub("", s)


def big(text):
    rows = ["", "", ""]
    for ch in text:
        g = BIG.get(ch, BIG[" "])
        for i in range(3):
            rows[i] += g[i] + " "
    return rows


def runs(chars, styles, paint):
    """Paint a line char by char, one escape sequence per run of equal style."""
    out, cur, buf = [], None, ""
    for c, sy in zip(chars, styles):
        if sy != cur and buf:
            out.append(paint(buf, *cur))
            buf = ""
        cur = sy
        buf += c
    if buf:
        out.append(paint(buf, *cur))
    return "".join(out)


def banner(label, p, W, paint):
    """A comet sweeps a rule left to right under the event label."""
    L = max(30, W - 1)
    txt = [ch for ch, _ in cells_of(" %s " % label)]
    s0 = (L - len(txt)) // 2
    x = int(p * (L + 18)) - 18
    flash = ("yellow", "b", "rev") if int(p * ANIM_FRAMES) % 2 == 0 else ("yellow", "b")
    chars, styles = [], []
    for i in range(L):
        if s0 <= i < s0 + len(txt):
            chars.append(txt[i - s0])
            styles.append(flash)
        elif x <= i < x + 18:
            k = i - x
            chars.append("━" if k < 12 else ("═" if k < 17 else "◆"))
            styles.append(("cyan", "b") if k > 8 else ("cyan",))
        else:
            chars.append("─")
            styles.append(("dim",))
    return runs(chars, styles, paint)


def cells_of(line):
    """ANSI line -> [(char, sgr codes)], one per column: the second column of a wide character is ""."""
    cells, cur, pos = [], "", 0
    for m in list(SGR.finditer(line)) + [None]:
        for ch in line[pos:m.start() if m else len(line)]:
            cells.append((ch, cur))
            if wide(ch):
                cells.append(("", cur))
        if m:
            code = m.group(1)
            cur = "" if code in ("", "0") else (cur + ";" + code if cur else code)
            pos = m.end()
    return cells


def line_of(cells):
    out, cur, left = [], "", False      # left: the cell before this one is the first half of a wide character
    for i, (ch, code) in enumerate(cells):
        if ch >= "\u2e80" and wide(ch):
            left = i + 1 < len(cells) and not cells[i + 1][0]
            ch = ch if left else " "    # an effect covers its other half
        else:
            ch = ch if ch or left else " "
            left = False
        if code != cur:
            out.append("\033[0m" if cur else "")
            if code:
                out.append("\033[%sm" % code)
            cur = code
        out.append(ch)
    if cur:
        out.append("\033[0m")
    return "".join(out)


def plan_snake(rng, W, H, h):
    """A snake that runs in straight stretches to eat the letters of c2pool, one after another."""
    word = "c2pool"
    food = [(rng.randint(4, max(5, H - 4)), rng.randint(4, max(5, W - 8)), ch) for ch in word]
    r, c = H - 3, 2
    path, eat = [(r, c)], []
    for fr, fc, _ in food:
        while (r, c) != (fr, fc):
            dr, dc = fr - r, fc - c
            if dc and (not dr or rng.random() < 0.6):
                k, step = min(abs(dc), rng.randint(6, 22)), (0, 1 if dc > 0 else -1)
            else:
                k, step = min(abs(dr), rng.randint(2, 6)), (1 if dr > 0 else -1, 0)
            for _ in range(k):
                r, c = r + step[0], c + step[1]
                path.append((r, c))
        eat.append(len(path) - 1)
    rank = [[rng.random() for _ in range(W)] for _ in range(H)]
    return dict(path=path, eat=eat, food=food, len0=10, grow=9, rank=rank, label="c2pool MINED BLOCK %s" % num(h))


def snake_fx(out, plan, p, W, c256):
    """Dim the view, play the snake over it, then dissolve the view back."""
    sn = plan.get("snake")
    if not sn:
        return out
    grid = [cells_of(l) for l in out]
    H = len(grid)
    for row in grid:
        if len(row) < W - 1:
            row.extend([(" ", "")] * (W - 1 - len(row)))
    dimc = "38;5;239" if c256 else "2"
    shim = "1;38;5;46" if c256 else "1;32"
    for r, row in enumerate(grid):
        rk = sn["rank"][min(r, len(sn["rank"]) - 1)]
        for c, (ch, code) in enumerate(row):
            k = rk[c % len(rk)]
            if p < SNAKE_A:
                dim = k < p / SNAKE_A
            elif p < SNAKE_B:
                dim = True
            else:
                t = (p - SNAKE_B) / (SNAKE_C - SNAKE_B)
                dim = k >= t
                if not dim and k > t - 0.15 and ch != " ":
                    row[c] = (ch, shim)            # freshly restored cells glow green
                    continue
            if dim:
                row[c] = (ch, dimc if ch != " " else "")
    path, L = sn["path"], len(sn["path"])
    g0 = SNAKE_A * 0.5
    if p >= g0:
        idx = min(L - 1, int(min(1.0, (p - g0) / (SNAKE_B - g0)) * (L - 1)))
        eaten = sum(1 for e in sn["eat"] if e < idx)
        length = sn["len0"] + sn["grow"] * eaten
        if p > SNAKE_B:                            # it leaves tail first
            length = int(length * max(0.0, 1 - (p - SNAKE_B) / 0.1))
        body = path[max(0, idx - length):idx + 1] if length > 0 else []
        n = len(body)
        for j, (r, c) in enumerate(body):
            if 0 <= r < H and 0 <= c < W - 1:
                if j == n - 1:
                    grid[r][c] = ("●", ("1;38;5;%d" % SNAKE_RAMP[0]) if c256 else "1;33")
                else:
                    lvl = 1 + int((n - 1 - j) * (len(SNAKE_RAMP) - 1) / float(max(1, n)))
                    lvl = min(lvl, len(SNAKE_RAMP) - 1)
                    grid[r][c] = ("█" if lvl <= 2 else ("▓" if lvl <= 4 else "▒"),
                                  ("38;5;%d" % SNAKE_RAMP[lvl]) if c256 else ("1;32" if lvl <= 3 else "32"))
        if p < SNAKE_B and eaten < len(sn["food"]):
            fr, fc, letter = sn["food"][eaten]
            if 0 <= fr < H and 0 <= fc < W - 1:
                blink = int(p * plan["frames"]) % 2 == 0
                grid[fr][fc] = (letter, ("1;97;41" if blink else "1;93;41") if c256 else ("1;31" if blink else "1;33"))
        if p < SNAKE_B + 0.05 and H > 2:
            word = "".join(f[2] for f in sn["food"])
            got = " ".join(word[:eaten] + "_" * (len(word) - eaten))
            title = "  ★ %s ★   snake: %s  " % (sn["label"], got)
            c0 = max(0, (W - 1 - len(title)) // 2)
            for i, ch in enumerate(title[:W - 1]):
                if c0 + i < W - 1:
                    grid[1][c0 + i] = (ch, "1;30;102" if c256 else "1;32")
    return [line_of(g) for g in grid]


def pacman_fx(out, plan, p, W, c256):
    """Pac-man runs along a row and eats it; a ghost follows and the row comes back behind it."""
    if not plan.get("pac"):
        return out
    grid = [cells_of(l) for l in out]
    H = len(grid)
    f = int(p * plan["frames"])
    span = 1.0 - max(t0 for _, t0 in plan["pac"])
    for r, t0 in plan["pac"]:
        q = (p - t0) / span
        if not (0 <= r < H and 0 <= q <= 1):
            continue
        row = grid[r]
        if len(row) < W - 1:
            row.extend([(" ", "")] * (W - 1 - len(row)))
        x = int(q * (W + 24)) - 2
        gx = x - 18
        for c in range(W - 1):
            if gx < c < x:
                row[c] = (" ", "")                                # eaten
        if x < W - 4 and f % 2 == 0:
            row[W - 4] = ("●", "1;93" if c256 else "1;33")     # the power pellet at the end of the row
        if 0 <= x < W - 1:
            row[x] = (("ᗧ" if f % 2 == 0 else "●") if c256 else ("C" if f % 2 == 0 else "O"), "1;93" if c256 else "1;33")
        if 0 <= gx < W - 1:
            row[gx] = ("ᗣ" if c256 else "M", ("1;91" if f % 4 < 2 else "1;95") if c256 else "1;31")
    return [line_of(g) for g in grid]


def plan_fx(kinds, st, W, H, seed):
    rng = random.Random(seed)
    frames = max(FX_FRAMES[k[0]] for k in kinds)
    dur = min(0.95, 13.0 / frames)       # each burst lives about 13 frames
    bursts = []
    snake = None
    pac = []

    def shells(n, rmin, rmax, cols, flash=False, crackle=False):
        for _ in range(n):
            bursts.append(dict(kind="shell", r0=rng.randint(2, max(3, H * 2 // 3)), c0=rng.randint(4, max(5, W - 6)),
                               R=rng.uniform(rmin, rmax), n=rng.choice((10, 12, 14, 16)), rot=rng.random() * 6.3,
                               cols=cols if flash else rng.sample(cols, min(2, len(cols))), flash=flash,
                               crackle=crackle, t0=rng.uniform(0, 1 - dur), dur=dur))

    def fountain(hh, waves, cols, flash=False):
        pos = st.rowpos.get(hh)
        if pos:
            for w in range(waves):
                bursts.append(dict(kind="fountain", r0=pos[0], c0=pos[1], n=12, v=rng.uniform(12, 16), g=10.0,
                                   cols=cols, flash=flash, t0=min(1 - dur, w * dur * 0.6), dur=dur))

    for k in kinds:
        if k[0] == "c2pool":           # a block mined by c2pool: the snake game
            snake = plan_snake(rng, W, H, k[1])
            gfr = SNAKE_A * 0.5
            for e, (fr, fc, _) in zip(snake["eat"], snake["food"]):
                t0 = min(1 - dur, gfr + (SNAKE_B - gfr) * e / float(len(snake["path"]) - 1))
                bursts.append(dict(kind="shell", pop=True, r0=fr, c0=fc, R=6, n=14, rot=rng.random() * 6.3,
                                   cols=["green", "yellow", "white"], flash=True, crackle=False, t0=t0, dur=dur))
            for _ in range(10):         # the finale while the view comes back
                bursts.append(dict(kind="shell", r0=rng.randint(2, max(3, H * 2 // 3)), c0=rng.randint(4, max(5, W - 6)),
                                   R=rng.uniform(7, 15), n=rng.choice((12, 14, 16)), rot=rng.random() * 6.3,
                                   cols=FX_COLS + ["white"], flash=True, crackle=False,
                                   t0=rng.uniform(SNAKE_B - 0.06, 1 - dur), dur=dur))
            continue
        if k[0] == "novote":           # a pac-man eats the proposal's row, a ghost puts it back
            pos = st.rowpos.get(k[1])
            pac.append((pos[0] if pos else H // 2, 0.08 * min(len(pac), 4)))
            continue
        if k[0] == "block":            # small shells all over the screen
            shells(4, 4, 8, FX_COLS)
        elif k[0] == "cross":          # a green fountain from the proposal's threshold mark
            fountain(k[1], 2, ["green", "yellow"])
            shells(2, 5, 8, ["green", "yellow"])
        elif k[0] == "selected":       # the selected proposal: big flashing shells and fountains
            fountain(k[1], 4, FX_COLS, True)
            shells(9, 9, 16, FX_COLS, flash=True)
        elif k[0] == "deadline":       # crackling magenta and gold
            shells(7, 6, 11, ["magenta", "yellow", "white"], crackle=True)
        elif k[0] == "trigger":        # a new superblock trigger
            shells(10, 8, 15, FX_COLS, flash=True)
        elif k[0] == "show":           # on demand (key f)
            shells(12, 7, 16, FX_COLS + ["white"], flash=True)
        elif k[0] == "superblock":     # the finale
            shells(16, 6, 18, FX_COLS + ["white"], flash=True)
    return dict(frames=frames, bursts=bursts, snake=snake, pac=pac)


def burst_points(b, q, f, H):
    """(row, col, glyph, colour, fade 0..4) for one burst at its own phase q."""
    pts = []
    if b["kind"] == "fountain":
        for k in range(b["n"]):
            a = math.pi * (0.12 + 0.76 * k / float(b["n"] - 1))
            col = b["cols"][(k + f) % len(b["cols"])] if b["flash"] else b["cols"][k % len(b["cols"])]
            for lag, ch in ((0.0, "✦" if q < 0.25 else ("*" if q < 0.6 else "·")), (0.08, "·")):
                t = q - lag
                if t > 0:
                    pts.append((b["r0"] - b["v"] * math.sin(a) * t + b["g"] * t * t,
                                b["c0"] + 2.0 * b["v"] * math.cos(a) * t, ch, col, min(4, int(t * 5))))
        return pts
    launch = 0.0 if b.get("pop") else 0.3   # a pop bursts in place, no rocket
    if q < launch:                      # the rocket climbs from the bottom with a short trail
        r = (H - 1) - ((H - 1) - b["r0"]) * (q / launch)
        return [(r, b["c0"], "^", "white", 0), (r + 1, b["c0"], "|", b["cols"][0], 1), (r + 2, b["c0"], "·", b["cols"][0], 3)]
    q2 = (q - launch) / (1 - launch)
    R = b["R"] * (1 - (1 - q2) ** 2)
    ch = "✦" if q2 < 0.2 else ("*" if q2 < 0.45 else ("+" if q2 < 0.7 else "·"))
    lvl = min(4, int(q2 * 5))
    drop = 5.0 * q2 * q2                # the sparks fall as they fade
    for k in range(b["n"]):
        a = 2 * math.pi * k / b["n"] + b["rot"]
        col = b["cols"][(k + f) % len(b["cols"])] if b["flash"] else b["cols"][k % len(b["cols"])]
        g = "x*+"[(k + f) % 3] if (b["crackle"] and q2 > 0.3) else ch
        pts.append((b["r0"] + R * math.sin(a) * 0.5 + drop, b["c0"] + R * math.cos(a), g, col, lvl))
        if q2 < 0.6:
            pts.append((b["r0"] + 0.55 * R * math.sin(a) * 0.5 + drop, b["c0"] + 0.55 * R * math.cos(a), "·", col, lvl + 1))
    if q2 < 0.15:
        pts.append((b["r0"], b["c0"], "@", "white", 0))
    return pts


def fx_code(col, lvl, c256):
    lvl = min(4, lvl)
    if c256:
        return "38;5;%d%s" % (RAMP[col][lvl], ";1" if lvl == 0 else "")
    return ("1;" if lvl < 2 else ("2;" if lvl >= 4 else "")) + Paint.CODES[col]


def overlay(out, plan, p, paint, W, c256=False):
    grid = [cells_of(l) for l in out]
    H = len(grid)
    f = int(p * plan["frames"])
    for b in plan["bursts"]:
        q = (p - b["t0"]) / b["dur"]
        if not 0 <= q <= 1:
            continue
        for r, c, ch, col, lvl in burst_points(b, q, f, H):
            r, c = int(round(r)), int(round(c))
            if 0 <= r < H and 0 <= c < W - 1:
                row = grid[r]
                if len(row) <= c:
                    row.extend([(" ", "")] * (c + 1 - len(row)))
                row[c] = (ch, fx_code(col, lvl, c256) if paint.on else "")
    return [line_of(g) for g in grid]


def plan_fall(grid, rng, ticks):
    """The letters of a screen by column, the lowest first: (row, (char, codes), tick when it lets go)."""
    cols = {}
    for r in range(len(grid) - 1, -1, -1):
        for c, cell in enumerate(grid[r]):
            if cell[0] != " " or "48;" in cell[1]:
                cols.setdefault(c, []).append((r, cell, int(rng.random() ** 1.5 * ticks)))
    return cols


def fallen(n):
    """Rows a letter has fallen n ticks after it let go: faster and faster, then one row a tick.

    More than one row a tick looks like jumping: a terminal can't draw a letter between two rows."""
    return 0 if n <= 0 else n * n // (2 * FALL_ACC) if n < FALL_ACC else n - FALL_ACC // 2


def fall_fx(grid, cols, n, how):
    """Draw falling letters into the grid, n ticks after the start.

    "pile": down to a heap at the bottom, as in the old DOS virus; "out": through the bottom of the
    screen; "in": from above the screen to their own places. What is below stops a letter."""
    H = len(grid)
    way = [fallen(k) for k in range(min(n, 2 * H + FALL_ACC) + 1)]
    last = len(way) - 1
    for c, letters in cols.items():
        floor = 3 * H if how == "out" else H
        for r, cell, t0 in letters:
            y = r + (way[min(n - t0, last)] if n > t0 else 0)
            if how == "in":
                y = min(r, y - H)
            floor = min(y, floor - 1)
            if 0 <= floor < H:
                grid[floor][c] = cell
    return grid


def flash(out, plan, p, kinds, W, c256):
    """Strobe the whole screen for the superblock and the voting deadline."""
    ks = {k[0] for k in kinds}
    if not ks & {"superblock", "deadline"}:
        return out
    f = int(p * plan["frames"])
    if not ((f < 12 and f % 2 == 0) or f % 8 == 0):   # fast strobe first, then a pulse every 8 frames
        return out
    sb = "superblock" in ks
    if c256:   # a coloured background on a terminal
        code = ("1;30;43" if sb else "1;97;45") if f % 4 == 0 else ("1;30;46" if sb else "1;30;43")
    else:      # the stream feed draws no backgrounds: flash the text colour instead
        code = ("1;33" if sb else "1;35") if f % 4 == 0 else "1;36"
    text = [plain(clip_ansi(l, W - 1)) for l in out]
    return ["\033[%sm%s\033[0m" % (code, l + " " * (W - 1 - width(l))) for l in text]


def fx_label(kinds, st, snap):
    nm = lambda hh: trunc(st.names.get(hh, hh[:8]), 30)
    ks = {k[0]: k for k in kinds}
    if "superblock" in ks:
        who = st.sb_miner[1] if (st.sb_miner and st.sb_miner[0] == ks["superblock"][1]) else ""
        return "★ SUPERBLOCK %s MINED ★%s" % (num(ks["superblock"][1]), ("  by " + tag_text(st, who)) if who and who != "?" else "")
    if "c2pool" in ks:
        who = st.miners.get(ks["c2pool"][1], "")
        return "★ c2pool MINED BLOCK %s ★%s" % (num(ks["c2pool"][1]), ("  " + who) if who and who != "?" else "")
    if "selected" in ks:
        return "★ %s PASSED THE THRESHOLD ★" % nm(ks["selected"][1])
    if "trigger" in ks:
        return "◆ NEW TRIGGER %s for superblock %s ◆" % (ks["trigger"][1][:8], num(snap["sb"]))
    if "deadline" in ks:
        return "◆ VOTING DEADLINE: trigger window open for superblock %s ◆" % num(ks["deadline"][1])
    crosses = [k[1] for k in kinds if k[0] == "cross"]
    if crosses:
        return "✓ %s passed the threshold%s" % (nm(crosses[0]), " (+%d more)" % (len(crosses) - 1) if len(crosses) > 1 else "")
    if "novote" in ks:
        n = sum(1 for k in kinds if k[0] == "novote")
        return "✗ NO vote on %s%s" % (nm(ks["novote"][1]), (" (+%d more)" % (n - 1)) if n > 1 else "")
    if "show" in ks:
        return "✦ FIREWORKS ✦"
    who = st.blk_miner[1] if (st.blk_miner and st.blk_miner[0] == snap["h"]) else ""
    return "◆ NEW BLOCK %s ◆%s" % (num(snap["h"]), ("  mined by " + tag_text(st, who)) if who and who != "?" else "")


def last_c2pool_block(rpc, st, h, back=300):
    """Height of the newest block with the c2pool tag in its coinbase, looking back at most `back` blocks."""
    for x in range(h, max(0, h - back), -1):
        if "c2pool" in block_miner(rpc, st, x).lower():
            return x
    return h


def demo_queue(kind, st, snap, rpc=None, novote="", cross=""):
    rows = snap["rows"]
    sel = next((r["hash"] for r in rows if st.highlight and r["hash"].startswith(st.highlight)), None)
    near = next((r["hash"] for r in rows if r["status"].startswith("short")), rows[0]["hash"] if rows else "")
    trig = snap["trigs"][0]["hash"] if snap["trigs"] else "0" * 8
    nv = next((r["hash"] for r in rows if novote and novote.lower() in r["name"].lower()), sel or near)
    picks = [r["hash"] for r in rows if cross and cross.lower() in r["name"].lower()]
    if picks:                          # the threshold shows run on these proposals instead
        near, sel = picks[0], picks[1] if len(picks) > 1 else picks[0]
    c2 = last_c2pool_block(rpc, st, snap["h"]) if (rpc and kind in ("c2pool", "all")) else snap["h"]
    one = {"c2pool": [("c2pool", c2)], "novote": [("novote", nv)],
           "trigger": [("trigger", trig)], "show": [("show", 0)], "block": [("block", snap["h"])], "cross": [("cross", near)], "selected": [("selected", sel or near)],
           "deadline": [("deadline", snap["sb"])], "superblock": [("superblock", snap["sb"] - snap["cycle"])]}
    order = {"all": ["block", "novote", "cross", "selected", "deadline", "superblock", "c2pool"],
             "sizes": ["block", "cross", "selected"]}.get(kind, [kind])
    return [one[k] for k in order]


def ease(p):
    return 1.0 - (1.0 - p) ** 3


def vu(vals):
    if not vals or max(vals) <= 0:
        return " " * len(vals)
    hi = float(max(vals))
    return "".join(" " if v <= 0 else SPARK[min(len(SPARK) - 1, int(v * (len(SPARK) - 1) / hi))] for v in vals)


def num(n, d=0):
    return ("{:,.%df}" % d).format(n)


def superblocks(rpc, st, sb, cycle, since, now, sb_epoch):
    """Times of the superblocks around the next one: (mined ones back to `since`, the next ones by estimate)."""
    past, height = [], sb - cycle
    while height > 0 and len(past) < SB_HISTORY:
        if height not in st.sb_times:
            st.sb_times[height] = int(rpc("getblockheader", rpc("getblockhash", height))["time"])
        past.append(st.sb_times[height])
        if past[-1] < since:
            break
        height -= cycle
    return past, [sb_epoch + k * cycle * TARGET_SPACING for k in range(SB_HISTORY)]


NODE_KINDS = (("returned", "RETURNED from a PoSe ban", ("green", "b")), ("banned", "PoSe-BANNED", ("red",)),
              ("registered", "new on the list", ("green",)), ("removed", "left the list", ("yellow",)))


def read_nodes(rpc, st, now):
    """Read type, addresses and payments of every node. False when that failed."""
    st.node_info_at = now
    try:
        full = rpc("masternode", "list", "json")
    except (RuntimeError, OSError):
        return False
    if not isinstance(full, dict) or not full:
        return False
    st.node_info = {}
    for k, v in full.items():
        if isinstance(v, dict):
            st.mn_type[clean(k)] = "evonode" if str(v.get("type", "")).lower() == "evo" else "masternode"
            st.node_info[clean(k)] = {f: clean(str(v.get(f, ""))) for f in NODE_FIELDS}
    return True


def node_changes(rpc, st, now):
    """Masternodes and evonodes that came back from a PoSe ban, got banned, joined or left the list: one event per kind.

    Their status changes the number of enabled nodes and with it the funding threshold. The node keeps counting the
    votes of a banned node; the votes of a node that leaves the list are dropped.
    """
    try:
        cur = rpc("masternode", "list", "status")
    except (RuntimeError, OSError):
        return                                           # an older node or a hiccup: again at the next refresh
    if not isinstance(cur, dict):
        return
    cur = {clean(k): str(v) for k, v in cur.items()}
    if any(k not in st.mn_type for k in cur) or now - st.node_info_at >= NODE_INFO_S:
        read_nodes(rpc, st, now)
        for k in cur:
            st.mn_type.setdefault(k, "node")             # not asked again
    old, st.mn_status = st.mn_status, cur
    enabled = [sum(1 for k, s in cur.items() if s == "ENABLED" and st.mn_type[k] == t) for t in ("masternode", "evonode")]
    if all(t != "node" for t in st.mn_type.values()):
        st.nodes = tuple(enabled)
    if old is not None:
        node_events(st, old, now)
    st.mn_type = {k: t for k, t in st.mn_type.items() if k in cur}


def node_events(st, old, now):
    """One event per kind for what differs between the status of the nodes before (`old`) and now."""
    cur = st.mn_status
    enabled = [sum(1 for k, s in cur.items() if s == "ENABLED" and st.mn_type.get(k) == t) for t in ("masternode", "evonode")]
    moved = {kind: [] for kind, _, _ in NODE_KINDS}
    for k, s in cur.items():
        was = old.get(k)
        if was is None:
            moved["registered"].append(k)
        elif was != "ENABLED" and s == "ENABLED":
            moved["returned"].append(k)
        elif was == "ENABLED" and s != "ENABLED":
            moved["banned"].append(k)
    moved["removed"] = [k for k in old if k not in cur]
    voted = {}
    if any(moved.values()):
        for votes in st.votes.values():
            for v in votes:
                voted[v[3]] = voted.get(v[3], 0) + 1
    for kind, word, style in NODE_KINDS:
        ks = sorted(moved[kind], key=lambda k: (st.mn_type.get(k) != "evonode", k))
        if not ks:
            continue
        count = ", ".join("%d %s%s" % (n, t, "s" if n > 1 else "") for t in ("evonode", "masternode", "node")
                          for n in [sum(1 for k in ks if st.mn_type.get(k) == t)] if n)
        each = []
        for k in ks[:3]:
            txid, _, idx = k.partition("-")
            each.append("%s…-%s%s" % (txid[:8], idx, " votes on %d" % voted[k] if voted.get(k) else ""))
        more = " +%d more" % (len(ks) - 3) if len(ks) > 3 else ""
        if kind == "returned":       # the latest votes list shows them too, between the votes
            back = [(now, "", "RETURN", 4 if st.mn_type.get(k) == "evonode" else 1, "return %s %d" % (k, now), k, voted.get(k, 0))
                    for k in ks]
            st.returns.extend(back)
            st.recent = sorted(st.recent + back, reverse=True)
        st.events.append((now, "%s: %s  (%s%s)  enabled now %s evonodes, %s masternodes"
                          % (word, count, ", ".join(each), more, num(enabled[1]), num(enabled[0])), "", style))


def change_text(r, was, was_thr, thr):
    """How the votes on a proposal moved from `was` (yes, no, abstain, absY); "" when they didn't."""
    parts = ["%+d%s" % (dv, tag) for dv, tag in ((r["yes"] - was[0], "Y"), (r["no"] - was[1], "N"), (r["ab"] - was[2], "A")) if dv]
    before, after = was[3] >= was_thr, r["abs"] >= thr
    if not parts and before == after:
        return ""
    word = "" if before == after else ("  PASSED the threshold %d" if after else "  fell below the threshold %d") % thr
    return "%s%s  → absY %d%s" % (" ".join(parts) + "  " if parts else "", r["name"], r["abs"], word)


def poll(rpc, st):
    now = time.time()
    h = int(rpc("getblockcount"))
    gi = rpc("getgovernanceinfo")
    cnt = rpc("gobject", "count")
    props = rpc("gobject", "list", "valid", "proposals") or {}
    trigs = rpc("gobject", "list", "valid", "triggers") or {}
    if st.bt_h != h:
        t1 = rpc("getblockheader", rpc("getblockhash", h))["time"]
        t0 = rpc("getblockheader", rpc("getblockhash", h - 48))["time"]
        td = rpc("getblockheader", rpc("getblockhash", h - 576))["time"]
        st.bt = max(30.0, (t1 - t0) / 48.0)
        st.bt_day = max(30.0, (t1 - td) / 576.0)
        st.bt_h = h

    thr = int(gi["fundingthreshold"])
    budget = float(gi["governancebudget"])
    sb = int(gi["nextsuperblock"])
    win = sb - int(gi["superblockmaturitywindow"])
    sb_epoch = now + (sb - h) * TARGET_SPACING
    cycle = int(gi.get("superblockcycle", 16616) or 16616)
    rows = []
    for hh, p in props.items():
        try:
            d = json.loads(p.get("DataString", "{}"))
        except ValueError:
            d = {}
        rows.append(dict(hash=hh, name=clean(d.get("name", hh[:12])), url=clean(d.get("url", "")),
                         created=int(p.get("CreationTime", 0) or 0), collateral=clean(p.get("CollateralHash", "")),
                         amount=float(d.get("payment_amount", 0) or 0),
                         addr=clean(d.get("payment_address", "")),
                         start=int(d.get("start_epoch", 0) or 0), end=int(d.get("end_epoch", 0) or 0),
                         abs=int(p.get("AbsoluteYesCount", 0)), yes=int(p.get("YesCount", 0)),
                         no=int(p.get("NoCount", 0)), ab=int(p.get("AbstainCount", 0))))
    rows.sort(key=lambda r: (r["abs"], r["hash"]), reverse=True)        # equal absY: Dash Core takes the greater hash first

    for i, r in enumerate(rows):
        r["rank"] = i + 1

    # multi-month proposals: payment k of n, counted in superblocks that fall into the payment window
    past, coming = superblocks(rpc, st, sb, cycle, min([max(r["start"], r["created"]) for r in rows] or [now]), now, sb_epoch)
    for r in rows:
        lo, hi = r["start"] - SB_FUDGE, r["end"] + SB_FUDGE
        r["past"] = [(sb - (i + 1) * cycle, t) for i, t in enumerate(past) if max(lo, r["created"]) <= t <= hi][::-1]
        r["coming"] = [(t, i == 0) for i, t in enumerate(coming) if lo <= t <= hi]
        gone = len(r["past"])
        r["npay"] = gone + len(r["coming"])
        r["kpay"] = gone + 1 if lo <= coming[0] <= hi else (0 if r["coming"] else r["npay"])

    if st.blk_miner is None or st.blk_miner[0] != h:
        st.blk_miner = (h, block_miner(rpc, st, h))
    if st.sb_miner is None or st.sb_miner[0] != sb - cycle or st.sb_miner[1] == "?":
        st.sb_miner = (sb - cycle, block_miner(rpc, st, sb - cycle))
    fx = []
    if st.last is not None:
        if st.last["h"] != h:
            mine = [x for x in range(max(st.last["h"] + 1, h - 5), h + 1) if "c2pool" in block_miner(rpc, st, x).lower()]
            fx.append(("c2pool", mine[-1]) if mine else ("block", h))
        if st.last.get("sb") == sb and st.last["h"] < win <= h:
            fx.append(("deadline", sb))
        if st.last.get("sb") != sb:
            fx.append(("superblock", st.last["sb"]))
    if st.last is not None and st.last.get("sb") != sb:
        # the superblock was mined: start a new tracking cycle
        st.first.clear()
        st.hist.clear()
        st.pulse.clear()
        st.events.clear()
        st.since = None
        st.prev = None
        st.prev_trig = {}
        st.start = now
        st.events.append((now, "SUPERBLOCK %s mined: tracking reset, next superblock %s"
                          % (num(st.last["sb"]), num(sb)), ""))

    alloc = 0.0
    for r in rows:
        st.names[r["hash"]] = r["name"]
        if r["start"] - SB_FUDGE > sb_epoch:
            r["status"] = "later"
        elif r["end"] + SB_FUDGE < sb_epoch:
            r["status"] = "ended"
        elif r["abs"] >= thr:
            if alloc + r["amount"] <= budget + 1e-8:
                alloc += r["amount"]
                r["status"] = "FUND"
            else:
                r["status"] = "nobudget"
        else:
            r["status"] = "short %d" % (thr - r["abs"])

    by_pay = {(r["addr"], round(r["amount"], 2)): r["hash"] for r in rows}
    tlist = []
    for th, t in trigs.items():
        try:
            d = json.loads(t.get("DataString", "{}"))
        except ValueError:
            d = {}
        if int(d.get("event_block_height", 0) or 0) != sb:
            continue                   # an executed one: the node keeps it for up to a whole cycle
        phs = [x for x in str(d.get("proposal_hashes", "")).split("|") if x]
        addrs = [x for x in str(d.get("payment_addresses", "")).split("|") if x]
        amts = []
        for x in str(d.get("payment_amounts", "")).split("|"):
            try:
                amts.append(float(x))
            except ValueError:
                pass
        if not phs:
            phs = [by_pay.get((a, round(m, 2)), "?") for a, m in zip(addrs, amts)]
        tlist.append(dict(hash=th, height=int(d.get("event_block_height", 0) or 0),
                          abs=int(t.get("AbsoluteYesCount", 0)), yes=int(t.get("YesCount", 0)),
                          no=int(t.get("NoCount", 0)), props=phs, total=sum(amts)))
    tlist.sort(key=lambda t: (-t["abs"], t["hash"]))
    if tlist:
        lead = set(tlist[0]["props"])
        for r in rows:
            if r["hash"] in lead:
                r["status"] = "IN-TRIG"
            elif r["status"] in ("FUND", "nobudget"):
                r["status"] = "not-in-T"

    for r in rows:                     # a proposal entering the leading trigger is a crossing too
        was = st.prev_status.get(r["hash"])
        if r["status"] == "IN-TRIG" and was is not None and was != "IN-TRIG" and st.last is not None and st.last.get("sb") == sb:
            fx.append(("selected" if is_marked(st, r["hash"]) else "cross", r["hash"]))
    st.prev_status = {r["hash"]: r["status"] for r in rows}
    node_changes(rpc, st, now)
    # vote-change events
    cur = {r["hash"]: (r["yes"], r["no"], r["ab"], r["abs"]) for r in rows}
    was_thr = st.last["thr"] if st.last is not None else thr        # it moves with the number of enabled masternodes
    if st.prev is not None and was_thr != thr:
        st.events.append((now, "threshold %d → %d" % (was_thr, thr), ""))
    if st.prev is not None:
        for r in rows:
            p0 = st.prev.get(r["hash"])
            if p0 is None:
                st.events.append((now, "new proposal: %s (%s DASH)" % (r["name"], num(r["amount"], 2)), r["hash"]))
                continue
            before, after = p0[3] >= was_thr, r["abs"] >= thr
            if after and not before:
                fx.append(("selected" if is_marked(st, r["hash"]) else "cross", r["hash"]))
            if r["no"] > p0[1]:
                fx.append(("novote", r["hash"]))
            text = change_text(r, p0, was_thr, thr)
            if text:
                st.events.append((now, text, r["hash"]))
            if (r["yes"], r["no"], r["ab"]) != tuple(p0[:3]):
                st.pulse[r["hash"]] = now
        for hh in st.prev:
            if hh not in cur:
                st.events.append((now, "proposal gone: %s" % st.names.get(hh, hh[:8]), hh))
    for t in tlist:
        if t["hash"] not in st.prev_trig:
            if st.last is not None and st.last.get("sb") == sb:
                fx.append(("trigger", t["hash"]))
                st.events.append((now, "TRIGGER %s for block %s: %d payments, absY %d"
                                  % (t["hash"][:8], num(t["height"]), len(t["props"]), t["abs"]), ""))
        else:
            dv = t["abs"] - st.prev_trig[t["hash"]]
            if dv:
                st.events.append((now, "trigger %s %+d → absY %d" % (t["hash"][:8], dv, t["abs"]), ""))
    for r in rows:
        st.first.setdefault(r["hash"], r["abs"])
        st.hist.setdefault(r["hash"], deque(maxlen=120)).append(r["abs"])
        r["drun"] = r["abs"] - st.first[r["hash"]]
        r["dpoll"] = r["abs"] - st.prev[r["hash"]][3] if (st.prev and r["hash"] in st.prev) else 0
    for t in tlist:
        t["dpoll"] = t["abs"] - st.prev_trig.get(t["hash"], t["abs"])
    st.prev = cur
    st.prev_trig = {t["hash"]: t["abs"] for t in tlist}

    snap = dict(now=now, h=h, thr=thr, cycle=cycle, budget=budget, alloc=alloc, sb=sb, win=win, rows=rows,
                trigs=tlist, votes=int(cnt.get("votes", 0)) if isinstance(cnt, dict) else 0)
    check_alerts(st, snap)
    st.last = snap
    if fx:
        st.fx_queue.append(fx)
    return snap


def check_alerts(st, snap):
    """Raise an alert when the --highlight proposal loses votes, crosses the threshold, drops out of the budget or changes its place in
    the triggers, and when the cutoff comes near. The first poll only takes the measure."""
    def alert(text, colour):
        st.alerts = (st.alerts + [(snap["now"], text, colour)])[-50:]
        st.ring = True

    sb, thr = snap["sb"], snap["thr"]
    same = st.cut_left is not None and st.cut_left[0] == sb              # not across a superblock: everything starts anew there
    r = next((r for r in snap["rows"] if st.home and r["hash"].startswith(st.home)), None)
    new = (r["abs"], thr, r["status"].split()[0]) if r else None
    if same and st.watch and not r:
        alert("%s is gone from the list of the node" % st.names.get(st.home, st.home[:8]), "red")
    elif same and st.watch and new != st.watch:
        (was, was_thr, before), (now, _, status) = st.watch, new
        stand = "absY %d of %d, %s" % (now, thr, "%d short" % (thr - now) if now < thr else "%d above" % (now - thr))
        if (was >= was_thr) != (now >= thr):
            alert("%s %s: %s" % (r["name"], "PASSED the threshold" if now >= thr else "FELL BELOW the threshold", stand), "green" if now >= thr else "red")
        elif now < was:
            alert("%s lost %d: %s" % (r["name"], was - now, stand), "red")
        if status != before and status == "IN-TRIG":
            alert("%s is in the leading trigger" % r["name"], "green")
        elif status != before and before == "IN-TRIG":
            alert("%s is no longer in the leading trigger" % r["name"], "red")
        elif status != before and status == "not-in-T":
            alert("%s is not in the leading trigger" % r["name"], "red")
        elif status == "nobudget" and before == "FUND":
            alert("%s has the votes but no longer fits the budget" % r["name"], "red")
        elif status == "FUND" and before == "nobudget":
            alert("%s fits the budget again" % r["name"], "green")
    st.watch = new
    blocks = snap["win"] - snap["h"]
    left = blocks * st.bt_day / 3600.0
    if same and st.cut_left[1] > 0:
        note = ", %s has absY %d of %d" % (r["name"], r["abs"], thr) if r else ""
        if blocks <= 0:
            alert("CUTOFF: the trigger window is open" + note, "yellow")
        else:
            for h in reversed(CUTOFF_H):                 # only the nearest one when several are passed at once
                if left <= h < st.cut_left[1]:
                    alert("CUTOFF in about %s, %s blocks%s" % ("%d days" % (h // 24) if h > 24 else "%d h" % h, num(blocks), note), "yellow")
                    break
        left = min(left, st.cut_left[1])                 # the estimate moves back and forth: every step counts once
    st.cut_left = (sb, left)


def scan_tempo(rpc, st, rows):
    now = time.time()
    ty1 = tn1 = ty6 = tn6 = c1 = c6 = 0
    recent = []
    rate = [0] * RATE_BUCKETS
    try:
        mc = rpc("masternode", "count")["detailed"]
        st.nodes = (int(mc["regular"]["enabled"]), int(mc["evo"]["enabled"]))
    except (RuntimeError, subprocess.TimeoutExpired, KeyError, TypeError, ValueError):
        pass                                             # an older node: no turnout in the details
    scan_ok = set()
    for r in rows:
        try:
            votes = rpc("gobject", "getcurrentvotes", r["hash"]) or {}
        except (RuntimeError, subprocess.TimeoutExpired):
            continue
        scan_ok.add(r["hash"])
        y1 = n1 = y6 = n6 = 0
        last = 0
        full = []
        for vk, v in votes.items():
            f = str(v).split(":")
            if len(f) < 5 or f[3] != "funding":
                continue
            try:
                t = int(f[1])
                w = int(f[4])
            except ValueError:
                continue
            last = max(last, t)
            full.append((t, f[2], w, f[0], vk))
            recent.append((t, r["hash"], f[2], w, vk, f[0]))
            b = int((now - t) // RATE_BUCKET_S)
            if 0 <= b < RATE_BUCKETS:
                rate[RATE_BUCKETS - 1 - b] += w
            age = now - t
            if age <= 3600:
                c1 += 1
                y1 += w if f[2] == "yes" else 0
                n1 += w if f[2] == "no" else 0
            if age <= 21600:
                c6 += 1
                y6 += w if f[2] == "yes" else 0
                n6 += w if f[2] == "no" else 0
        st.tempo[r["hash"]] = (y1, n1, y6, n6, last)
        st.votes[r["hash"]] = sorted(full)
        ty1 += y1
        tn1 += n1
        ty6 += y6
        tn6 += n6
    for height in sorted({h for r in rows for h, _ in r["past"]}, reverse=True):
        superblock_payouts(rpc, st, height)
    st.tempo_tot = (c1, ty1, tn1, c6, ty6, tn6)
    st.scan_ok = scan_ok
    st.recent = sorted(recent + list(st.returns) + lost_lines(st), reverse=True)
    set_moves(st, now)
    # first-seen time drives the fade; votes already there at start are not "new"
    st.seen = {e[4]: st.seen.get(e[4], now if st.scanned else 0.0) for e in st.recent}
    st.scanned = True
    st.rate = rate
    st.tempo_at = now


def short_hash(text):
    """The start of a hash, enough to tell them apart; a voter keeps the output index: 'txid-1'."""
    txid, dash, idx = clean(text).partition("-")
    return txid[:16] + dash + idx


def open_history(st, args):
    """Read the history file: one JSON list per line; a damaged line is skipped.

    ["vote", hash, time signed, proposal, outcome, weight, voter], ["prop", hash, created, start, end, name], ["cut", height, time],
    ["key", voter, voting address], ["lost", time seen, why, voter, [vote hashes]]. FILE.last holds what the screen showed last.
    """
    if args.history == "off":
        return
    path = os.path.expanduser(args.history or HISTORY)
    if not (args.history or args.record or os.path.exists(path)):
        return
    if os.path.exists(path):
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    d = json.loads(line)
                    if d[0] == "vote":
                        st.old_votes[str(d[1])] = (int(d[2]), str(d[3]), str(d[4]), int(d[5]), str(d[6]))
                    elif d[0] == "prop":
                        st.old_props[str(d[1])] = (int(d[2]), int(d[3]), int(d[4]))
                    elif d[0] == "cut":
                        st.cuts[int(d[1])] = int(d[2])
                    elif d[0] == "key":
                        st.voting[str(d[1])] = str(d[2])
                    elif d[0] == "lost" and d[2] in LOST_WHY:
                        for key in d[4]:
                            st.lost.setdefault(str(key), (int(d[1]), d[2]))      # two of us may have seen it: the first time counts
                except (ValueError, TypeError, IndexError, KeyError):
                    continue
    st.hist_path, st.old_lost = path, list(st.lost)
    try:
        with open(path + ".last", encoding="utf-8") as f:
            d = json.load(f)
        st.last_run = {"t": int(d["t"]), "thr": int(d["thr"]), "nodes": {str(k): (str(s), str(t)) for k, (s, t) in d["nodes"].items()},
                       "props": {str(k): (int(y), int(n), int(a), int(b), clean(str(name))) for k, (y, n, a, b, name) in d["props"].items()}}
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        st.last_run = None


def timelines(st, votes):
    """What single votes did to absY: {(voter, proposal): [(time, change)...]} from {hash: (time, proposal, outcome, weight, voter)}.

    A node's newer vote replaces the older one, and a lost vote (st.lost) is taken back at the time that was seen.
    """
    by = {}
    for key, (t, p, outcome, w, voter) in votes.items():
        by.setdefault((voter, p), []).append((t, key, {"yes": w, "no": -w}.get(outcome, 0)))
    out = {}
    for pair, each in by.items():
        each.sort()
        was, line = 0, []
        for i, (t, key, value) in enumerate(each):
            line.append((t, value - was))
            was = value
            if key in st.lost:
                seen = max(t, st.lost[key][0])
                line.append((min(seen, each[i + 1][0]) if i + 1 < len(each) else seen, -value))
                was = 0
        out[pair] = line
    return out


def set_moves(st, now):
    """Work out how absY of the scanned proposals moved, from every vote known: the current, the replaced and the lost ones."""
    names = {short_hash(h): h for h in st.scan_ok}
    votes = {k: v for k, v in st.old_votes.items() if v[1] in names}
    stands = {}
    for t, h, outcome, w, vk, voter in (v for v in st.recent if v[2] not in NOT_VOTES):
        if h in st.scan_ok:
            key, p, who = short_hash(vk), short_hash(h), short_hash(voter)
            votes[key] = (t, p, outcome, w, who)
            stands[who, p] = {"yes": w, "no": -w}.get(outcome, 0)
    moves = {h: [] for h in st.scan_ok}
    for (voter, p), line in timelines(st, votes).items():
        rest = stands.get((voter, p), 0) - sum(d for _, d in line)          # gone, but not explained yet
        moves[names[p]] += [(min(t, now), d) for t, d in line + ([(now, rest)] if rest else []) if d]
    ends = [now - TREND_H * 3600 * (1 - k / float(TREND_N - 1)) for k in range(TREND_N)]
    for h, line in moves.items():
        st.moves[h] = sorted(line)
        st.trend[h] = [sum(d for t, d in line if t <= e) for e in ends]


def lost_lines(st):
    """The votes that the node dropped, as lines for the latest votes: (time seen, hash, "LOST", weight, key, voter, outcome, why, time signed)."""
    names = {short_hash(h): h for h in st.scan_ok}
    full = {short_hash(k): k for k in st.mn_status or {}}
    out = []
    for key, (seen, why) in st.lost.items():
        t, p, outcome, w, voter = st.old_votes.get(key, (0, "", "", 0, ""))
        if p in names:
            out.append((seen, names[p], "LOST", w, "lost " + key, full.get(voter, voter), outcome, why, t))
    return out


def lost_events(st, keys):
    """Changes that tell which nodes lost their votes and why, one for each node, or one for all when they are many."""
    names = {short_hash(h): h for h in st.scan_ok}
    groups = {}
    for key in keys:
        seen, why = st.lost[key]
        t, p, outcome, w, voter = st.old_votes.get(key, (0, "", "", 0, ""))
        if p in names:
            groups.setdefault((seen, why), {}).setdefault(voter, []).append((names[p], outcome, w))
    out = []
    for (seen, why), nodes in sorted(groups.items()):
        each = [[v] for v in sorted(nodes)] if len(nodes) <= 5 else [sorted(nodes)]
        for part in each:
            votes = [v for voter in part for v in nodes[voter]]
            txid, _, idx = part[0].partition("-")
            who = "%s %s…-%s" % ("evonode" if votes[0][2] >= 4 else "masternode", txid[:8], idx) if len(part) == 1 else "%d nodes" % len(part)
            count = lambda vs: ", ".join("%s %d" % (o, n) for o in ("yes", "no", "abstain") for n in [sum(1 for v in vs if v[1] == o)] if n)
            mine = [v for v in votes if st.home and v[0].startswith(st.home)]
            on = mine or (votes if len(votes) == 1 else [])
            text = ""
            if on:
                text = "%s on %s" % (on[0][1] if len(on) == 1 else count(on), st.names.get(on[0][0], on[0][0][:8]))
            if len(votes) > len(on):
                text += "%s%d votes: %s" % ("; in all " if text else "", len(votes), count(votes))
            out.append((seen, "VOTES LOST: %s %s  (%s)" % (who, LOST_WHY[why][len(part) > 1], text), mine[0][0] if mine else "", ("yellow", "b")))
    return out


def find_lost(rpc, st, now):
    """Votes seen before that the node no longer has although their proposal is still listed. Returns lines for the history file.

    A new vote replaces the old one, that is not a loss. Dash Core drops the votes of a node that leaves the list (its
    collateral was spent) and those of a node whose voting key changes. A PoSe ban keeps them.
    """
    listed = {short_hash(h) for h in st.scan_ok}         # a proposal that ran out takes its votes along: no loss either
    votes = [v for v in st.recent if v[2] not in NOT_VOTES]
    there = {(short_hash(v[5]), short_hash(v[1])) for v in votes}
    back = [k for k in (short_hash(v[4]) for v in votes) if st.lost.pop(k, None)]           # the node was still loading its votes
    last = {}
    for key, (t, p, _, _, voter) in st.old_votes.items():
        if p in listed and (voter, p) not in there and (t, key) > last.get((voter, p), (0, "")):
            last[voter, p] = (t, key)
    new = {}
    for (voter, _), (_, key) in last.items():
        if key not in st.lost:
            new.setdefault(voter, []).append(key)
    lines = []
    if new:
        if not read_nodes(rpc, st, now):
            return []                                    # the reason is not known: again after the next scan
        home = {short_hash(k): v["votingaddress"] for k, v in st.node_info.items()}
        for voter, keys in sorted(new.items()):
            why = "left" if voter not in home else "key" if st.voting.get(voter, home[voter]) != home[voter] else "node"
            lines.append(["lost", int(now), why, voter, sorted(keys)])
            for key in keys:
                st.lost[key] = (int(now), why)
        st.events.extend(lost_events(st, [k for keys in new.values() for k in keys]))
    else:
        home = {short_hash(k): v["votingaddress"] for k, v in st.node_info.items()}
    if new or back:
        st.recent = sorted([v for v in st.recent if v[2] != "LOST"] + lost_lines(st), reverse=True)
        set_moves(st, now)
    for voter in sorted({v for v, _ in there}):
        if home.get(voter) and st.voting.get(voter) != home[voter]:
            st.voting[voter] = home[voter]
            lines.append(["key", voter, home[voter]])
    return lines


def since_last_run(st, snap, off):
    """At the start: put what changed since the screen was last open at the head of the changes."""
    last, now, seen = st.last_run, snap["now"], list(st.events)
    since = last["t"] if last else now - 86400
    st.events.clear()
    losses = lost_events(st, [k for k in st.old_lost if k in st.lost and st.lost[k][0] > since])
    if not last:
        st.events.extend(losses)
    else:
        thr, rows = snap["thr"], {r["hash"]: r for r in snap["rows"]}
        if last["nodes"] and st.mn_status:
            now_types, st.mn_type = st.mn_type, dict({k: t for k, (_, t) in last["nodes"].items()}, **st.mn_type)
            node_events(st, {k: s for k, (s, _) in last["nodes"].items()}, now)
            st.mn_type = now_types
        if last["thr"] != thr:
            st.events.append((now, "threshold %d → %d" % (last["thr"], thr), ""))
        for h, was in last["props"].items():
            if h not in rows:
                st.events.append((now, "proposal gone: %s" % was[4], h))
        # the list turns it around: the losses, first those of the --highlight proposal, then that one, the others from the top of the table
        ours = lambda h: bool(st.home) and h.startswith(st.home)
        for r in sorted(snap["rows"], key=lambda r: (ours(r["hash"]), r["abs"])):
            was = last["props"].get(r["hash"])
            text = change_text(r, was, last["thr"], thr) if was else "new proposal: %s (%s DASH)" % (r["name"], num(r["amount"], 2))
            if text:
                st.events.append((now, text, r["hash"]))
        st.events.extend(sorted(losses + seen, key=lambda e: (ours(e[2]), e[0])))
        some = bool(st.events)
        cast = sum(1 for v in st.recent if v[2] not in NOT_VOTES and v[0] > since)
        gone = [v[5] for v in st.recent if v[2] == "LOST" and v[0] > since]
        text = "SINCE THE LAST RUN, %s, %s ago: " % (time.strftime("%m-%d %H:%M", time.gmtime(since + off * 3600)), ago(now - since))
        lost = " of %d node%s" % (len(set(gone)), "s" if len(set(gone)) > 1 else "") if gone else ""
        text += "%s vote%s cast, %s%s lost" % (num(cast), "" if cast == 1 else "s", num(len(gone)), lost) if some or cast else "nothing changed"
        seen = [(now, text, "", ("cyan", "b"))]
        st.since = since
    st.events.extend(seen)


def keep_last_run(st, snap):
    """Remember what the screen shows, for since_last_run()."""
    if not st.hist_path or st.mn_status is None:
        return
    d = {"t": int(snap["now"]), "thr": snap["thr"], "nodes": {k: (s, st.mn_type.get(k, "node")) for k, s in st.mn_status.items()},
         "props": {r["hash"]: (r["yes"], r["no"], r["ab"], r["abs"], r["name"]) for r in snap["rows"]}}
    os.makedirs(os.path.dirname(os.path.abspath(st.hist_path)), exist_ok=True)
    temp = "%s.last.%d" % (st.hist_path, os.getpid())
    with open(temp, "w", encoding="utf-8") as f:
        json.dump(d, f, separators=(",", ":"))
    os.replace(temp, st.hist_path + ".last")


def keep_history(rpc, st, snap):
    """After a scan: remember the votes, proposals and the last cutoff, and add what is new to the file. Number of new votes."""
    new = []
    cut = snap["win"] if snap["h"] >= snap["win"] else snap["win"] - snap["cycle"]
    if cut > 0 and cut not in st.cuts:
        st.cuts[cut] = int(rpc("getblockheader", rpc("getblockhash", cut))["time"])
        new.append(["cut", cut, st.cuts[cut]])
    for r in snap["rows"]:
        key = short_hash(r["hash"])
        if key not in st.old_props:
            st.old_props[key] = (r["created"], r["start"], r["end"])
            new.append(["prop", key, r["created"], r["start"], r["end"], r["name"]])
    n = 0
    for t, hh, outcome, w, vk, voter in (v for v in st.recent if v[2] not in NOT_VOTES):
        key = short_hash(vk)
        if key not in st.old_votes:
            v = st.old_votes[key] = (t, short_hash(hh), clean(outcome), w, short_hash(voter))
            new.append(["vote", key] + list(v))
            n += 1
    new += find_lost(rpc, st, time.time())
    if st.hist_path and new:
        os.makedirs(os.path.dirname(os.path.abspath(st.hist_path)), exist_ok=True)
        text = "".join(json.dumps(x, separators=(",", ":")) + "\n" for x in new)
        with open(st.hist_path, "ab+") as f:
            if f.tell():
                f.seek(-1, os.SEEK_END)
                if f.read(1) != b"\n":               # the last writer was cut off: start a new line
                    text = "\n" + text
            f.write(text.encode())                   # one write: a second govwatch adds its own lines, doubles do no harm
    return n


def voters(st, r, now):
    """Who stands behind the votes on a proposal, by voting address, and who is silent. None until the node list is read.

    {"yes" / "no" / "abstain": [(weight, address, evonodes, masternodes)...], "silent": [(weight, address, evonodes,
    masternodes, last vote, yes votes, no votes)...]}, the greatest first. Silent: enabled nodes without a vote on this
    proposal that voted on another listed one in the last ACTIVE_DAYS.
    """
    if not st.node_info or r["hash"] not in st.votes:
        return None
    made_from = (st.recent, st.node_info)
    old = st.wcache.get(r["hash"])
    if old and old[0][0] is made_from[0] and old[0][1] is made_from[1]:
        return old[1]
    home = lambda voter: st.node_info.get(voter, {}).get("votingaddress") or "node " + voter[:12] + "…"
    out, here = {}, set()
    for outcome in ("yes", "no", "abstain"):
        groups = {}
        for t, o, w, voter, _ in st.votes[r["hash"]]:
            here.add(voter)
            if o == outcome:
                g = groups.setdefault(home(clean(voter)), [0, 0, 0])
                g[0] += w
                g[1 if w >= 4 else 2] += 1
        out[outcome] = sorted(((g[0], a, g[1], g[2]) for a, g in groups.items()), key=lambda g: (-g[0], g[1]))
    nodes = {}
    for v in st.recent:
        if v[2] in NOT_VOTES or v[5] in here or st.mn_status is None or st.mn_status.get(clean(v[5])) != "ENABLED":
            continue
        n = nodes.setdefault(v[5], [v[3], 0, 0, 0])
        n[1] = max(n[1], v[0])
        n[2] += v[2] == "yes"
        n[3] += v[2] == "no"
    groups = {}
    for voter, (w, last, yes, no) in nodes.items():
        if now - last < ACTIVE_DAYS * 86400:
            g = groups.setdefault(home(clean(voter)), [0, 0, 0, 0, 0, 0])
            g[0] += w
            g[1 if w >= 4 else 2] += 1
            g[3] = max(g[3], last)
            g[4] += yes
            g[5] += no
    out["silent"] = sorted(((g[0], a) + tuple(g[1:]) for a, g in groups.items()),
                           key=lambda g: (-g[0], -g[5] / float(max(1, g[5] + g[6])), -g[4], g[1]))
    st.wcache[r["hash"]] = (made_from, out)
    return out


def enough(groups, part):
    """How many of the greatest groups it takes to reach a weight; None when all of them don't."""
    total = 0
    for i, g in enumerate(groups):
        total += g[0]
        if total >= part:
            return i + 1
    return None


def forecast(st, snap, r, cut_t, now):
    """How comparable proposals moved from this point before a cutoff to the cutoff: their sorted changes of absY and the
    number of cycles they come from. Comparable: new ones for a proposal that has not seen a cutoff yet, else those
    that were carried over from an earlier cycle.
    """
    if not st.cuts or not st.old_votes:
        return [], 0
    key = ("move", r["hash"])
    old = st.wcache.get(key)
    if old and old[0] == (st.tempo_at, snap["h"]):
        return old[1]
    month = snap["cycle"] * TARGET_SPACING
    left, new = cut_t - now, r["created"] > max(st.cuts.values())
    by = {}
    for (_, h), line in timelines(st, st.old_votes).items():
        by.setdefault(h, []).extend(line)
    moves, cycles = [], set()
    for height, c in st.cuts.items():
        for h, line in by.items():
            created, _, end = st.old_props.get(h, (0, 0, 0))
            if not created or created > c or end + SB_FUDGE < c or (created > c - month) != new:
                continue
            moves.append(sum(d for t, d in line if c - left < t <= c))
            cycles.add(height)
    st.wcache[key] = ((st.tempo_at, snap["h"]), (sorted(moves), len(cycles)))
    return st.wcache[key][1]


def is_marked(st, h):
    """The selected proposal and the --highlight one both get the biggest show."""
    return any(x and h.startswith(x) for x in (st.highlight, st.home))


KEY_SEQ = {b"[A": "up", b"OA": "up", b"[B": "down", b"OB": "down", b"[5~": "pgup", b"[6~": "pgdn",
           b"[H": "home", b"OH": "home", b"[1~": "home", b"[7~": "home",
           b"[F": "end", b"OF": "end", b"[4~": "end", b"[8~": "end", b"[Z": "backtab",
           b"[D": "left", b"OD": "left", b"[C": "right", b"OC": "right"}
KEY_CHR = {b"k": "up", b"j": "down", b"g": "older", b"G": "newer", b"f": "fire", b"F": "fire",
           b"\r": "open", b"\n": "open", b" ": "space", b"q": "quit", b"Q": "quit", b"\t": "tab",
           b"c": "changes", b"C": "changes", b"v": "votes", b"V": "votes",
           b"b": "blocks", b"B": "superblocks",
           b"s": "sort", b"S": "sort", b"r": "reverse", b"R": "reverse", b"/": "filter",
           b"a": "seen", b"A": "seen", b"p": "voters", b"P": "voters", b"n": "silent", b"N": "silent", b"h": "help", b"H": "help", b"?": "help", b"=": "only"}
ESC_SEQ = re.compile(rb"\x1b(\[[<0-9;]*[@-~]|O[@-~])")
MOUSE = re.compile(rb"\[<(\d+);(\d+);(\d+)M")          # a button press in the SGR form: button; column; row


def split_keys(buf, final=False):
    """Terminal input -> (key names, bytes to keep). A lone ESC is the Esc key only when `final`: no more bytes came.

    A character comes out as ("char", byte): what it means depends on whether a filter is being typed.
    A left click comes out as ("click", screen row, screen column), a wheel notch as ("wheel", screen row, -1 up or 1 down).
    """
    out = []
    while buf:
        if buf[:1] == b"\x1b":
            m = ESC_SEQ.match(buf)
            if m:
                mouse = MOUSE.fullmatch(m.group(1))
                if mouse:
                    button = int(mouse.group(1)) & ~28       # without Shift, Alt and Ctrl
                    if button == 0:
                        out.append(("click", int(mouse.group(3)) - 1, int(mouse.group(2)) - 1))
                    elif button in (64, 65):
                        out.append(("wheel", int(mouse.group(3)) - 1, -1 if button == 64 else 1))
                elif m.group(1) in KEY_SEQ:
                    out.append(KEY_SEQ[m.group(1)])
                buf = buf[m.end():]
                continue
            if not final and re.fullmatch(rb"\x1b(\[[<0-9;]*|O)?", buf):
                break                                    # the rest of the sequence is still on its way
            out.append("esc")
            buf = buf[1:]
            continue
        out.append(("char", buf[:1]))
        buf = buf[1:]
    return out, buf


def move_selection(st, rows, key):
    """Apply one navigation key to the selection. True when it changed something."""
    if key == "open":
        if not st.detail and rows and not any(st.highlight and r["hash"].startswith(st.highlight) for r in rows):
            st.highlight, st.nav = rows[min(st.top, len(rows) - 1)]["hash"], True      # nothing selected: the first row
        st.detail = bool(rows) and not st.detail
        return True
    if key == "esc" and st.detail:
        st.detail = False
        return True
    if key == "esc":
        with on_table(st):
            changed = st.nav or st.vsort != ("rank", False) or st.vcol is not None
            st.vsort, st.vcol = ("rank", False), None
        st.highlight, st.nav, st.top = st.home, False, 0
        return changed
    if not rows or key not in ("up", "down", "pgup", "pgdn", "home", "end"):
        return False
    cur = next((i for i, r in enumerate(rows) if st.highlight and r["hash"].startswith(st.highlight)), None)
    last = len(rows) - 1
    if key in ("home", "end"):
        new = 0 if key == "home" else last
    elif cur is None:                                    # nothing selected yet: start at the edge the key points from
        new = 0 if key in ("down", "pgdn") else min(last, st.top + st.page - 1)
    else:
        step = {"up": -1, "down": 1, "pgup": -st.page, "pgdn": st.page}[key]
        new = max(0, min(last, cur + step))
    st.highlight, st.nav = rows[new]["hash"], True
    return True


def click(st, row, now):
    """A left click on a screen row: select, open on a double click, leave the details. True when it changed something."""
    h0, t0 = st.clicked
    st.clicked = (None, now)
    if st.detail:
        if now - t0 < DOUBLE_S:         # one click too many after the double click that opened it
            return False
        st.detail = False
        return True
    h = st.lines.get(row)
    if h is None:
        return False
    if h == h0 and now - t0 < DOUBLE_S:
        st.detail = True
    else:
        st.clicked = (h, now)
    st.highlight, st.nav = h, True
    return True


def list_at(st, row):
    """The list under the table drawn at this screen row, if any."""
    return next((name for name, (top, first, n, _) in st.boxes.items() if top <= row < first + n), None)


def scroll_list(st, name, key, page=None):
    """Move one of the LISTS. True when it moved."""
    _, _, n, total = st.boxes.get(name, (0, 0, 1, 0))
    s = st.scroll[name]
    if key == "home":
        new = 0
    elif key == "end":
        new = total
    else:
        new = s + {"up": -1, "down": 1, "pgup": -n, "pgdn": n}.get(key, page or 0)
    new = max(0, min(new, total - n))
    st.scroll[name], st.anchor[name] = new, None
    return new != s


def vote_keys(st):
    """The latest votes list has the focus, or one of the SHEETS the whole screen."""
    return not st.detail and (st.expand in SHEETS or (st.expand is None and st.focus == "votes"))


# the columns of the votes on the whole screen: name, screen column, what to sort by, does it start with the greatest
VOTE_COLS = (("time", 3, lambda st, v: v[0], True),
             ("vote", 23, lambda st, v: ("no", "yes", "abstain").index(v[2]) if v[2] in ("no", "yes", "abstain") else 3, False),
             ("type", 31, lambda st, v: v[3], True),
             ("voter", 46, lambda st, v: v[5], False),
             ("proposal", 64, lambda st, v: (not v[1], st.names.get(v[1], v[1]).lower(), v[1]), False))
# the same for the blocks and the superblocks; their lines are dicts of what col_values() shows
BLOCK_COLS = (("height", 3, lambda st, b: b[1], True), ("time", 13, lambda st, b: b[0], True), ("gap", 34, lambda st, b: b[5]["gap"], True),
              ("pool-gap", 39, lambda st, b: b[5]["again"][0] if b[5]["again"] else -1e9, True),
              ("pool", 50, lambda st, b: b[2].lower(), False), ("txs", 68, lambda st, b: b[5]["txs"], True),
              ("size", 77, lambda st, b: b[5]["size"], True), ("fees", 88, lambda st, b: b[5]["fees"], True),
              ("lock", 95, lambda st, b: b[5]["lock"], False), ("miner", 103, lambda st, b: b[5]["miner"].lower(), False))
SUPER_COLS = (("height", 3, lambda st, b: b[1], True), ("time", 13, lambda st, b: b[0], True), ("count", 32, lambda st, b: b[5]["count"], True),
              ("paid", 45, lambda st, b: b[5]["paid"], True), ("budget", 55, lambda st, b: b[5]["budget"], True),
              ("used", 66, lambda st, b: b[5]["used"], True), ("unused", 76, lambda st, b: b[5]["unused"], True),
              ("pool", 85, lambda st, b: b[2].lower(), False), ("miner", 101, lambda st, b: b[5]["miner"].lower(), False))


STATUS_ORDER = ("IN-TRIG", "FUND", "not-in-T", "nobudget", "short", "later", "ended")
# the proposal table: what the filter calls a column, its title, what to sort by, does it start with the greatest
TABLE_COLS = (("rank", "#", lambda st, r: r["rank"], False), ("proposal", "proposal", lambda st, r: r["name"].lower(), False),
              ("dash", "DASH", lambda st, r: r["amount"], True), ("pays", "pays", lambda st, r: (r["npay"], r["kpay"]), True),
              ("absy", "absY", lambda st, r: r["abs"], True), ("yes", "yes", lambda st, r: r["yes"], True), ("no", "no", lambda st, r: r["no"], True),
              ("ab", "ab", lambda st, r: r["ab"], True), ("run", "run", lambda st, r: r["drun"] or 0, True), ("poll", "poll", lambda st, r: r["dpoll"] or 0, True),
              ("1h", "1h y/n", lambda st, r: net_votes(st, r, 0), True), ("6h", "6h y/n", lambda st, r: net_votes(st, r, 2), True),
              ("status", "status", lambda st, r: (STATUS_ORDER.index(r["status"].split()[0]), -r["abs"]), False),
              ("trend", "trend", lambda st, r: trend_move(st, r), True))


def net_votes(st, r, i):
    """Yes minus no of the last hour (i = 0) or six hours (i = 2)."""
    tp = st.tempo.get(r["hash"])
    return tp[i] - tp[i + 1] if tp else 0


def trend_move(st, r):
    series = st.trend.get(r["hash"])
    return series[-1] - series[0] if series else 0


def table_rows(st, rows):
    """The proposals as the table shows them: filtered and sorted; as they come, by absY, when nothing is chosen."""
    st.table_from = rows
    with on_table(st):
        words = st.vfilter.lower().split()
        if words:
            rows = [r for r in rows if vote_match(st, r, words)]
        if st.vsort != ("rank", False):
            by, big = next(c[2:] for c in TABLE_COLS if c[0] == st.vsort[0])
            rows = sorted(rows, key=lambda r: by(st, r), reverse=big != st.vsort[1])
    return rows


def table_place(st, rows, r):
    """'3 of 12': where a proposal stands in the table."""
    rows = table_rows(st, rows)
    return "%d of %d" % (rows.index(r) + 1, len(rows)) if r in rows else "not in the filter"


def table_keys(st):
    """The arrow keys move in the proposal table."""
    return not (st.expand or st.detail or st.vdetail or st.who) and st.focus == "table"


def sheet_cols(st):
    if sheet(st) == "table":
        return tuple((c[0], st.table_at[c[0]]) + c[2:] for c in TABLE_COLS if c[0] in st.table_at)
    return {"blocks": BLOCK_COLS, "superblocks": SUPER_COLS}.get(sheet(st), VOTE_COLS)


FILTER_WORDS = {"yes": (2, "yes"), "no": (2, "no"), "abstain": (2, "abstain"), "return": (2, "RETURN"), "lost": (2, "LOST"),
                "x4": (3, 4), "evo": (3, 4), "evonode": (3, 4), "x1": (3, 1), "mn": (3, 1), "masternode": (3, 1)}


def col_word(st, word):
    """'voter:0bbf' -> ("voter", ":", "0bbf"), 'gap>10' -> ("gap", ">", "10"); None for a word without a column."""
    m = re.match("(%s)([:=<>])(.*)$" % "|".join(c[0] for c in sheet_cols(st)), word)
    return m.groups() if m else None


def col_values(st, v, col):
    """What a vote or a block shows in a column, in lower case; the first one is what the key = filters by."""
    if sheet(st) == "table":
        if col == "proposal":
            return [v["name"].lower().replace(" ", "_"), v["hash"], v["name"].lower()]
        if col == "status":
            return [v["status"].split()[0].lower(), v["status"].lower()]
        if col == "pays":
            return ["%d/%d" % (v["kpay"], v["npay"])]
        return ["%g" % round(next(c[2] for c in TABLE_COLS if c[0] == col)(st, v), 2)]
    if sheet(st) != "votes":
        d = v[5]
        if col == "time":
            t = time.gmtime(v[0] + st.utc_offset * 3600)
            day = time.strftime("%Y-%m-%d", t)
            return [day[5:], time.strftime("%m-%d %H:%M:%S", t)] if sheet(st) == "blocks" else [day, time.strftime("%Y-%m-%d %H:%M", t)]
        if col in ("pool", "miner"):
            text = (v[2] if col == "pool" else d["miner"]).lower()
            return [text.replace(" ", "_"), text]
        return [{"height": lambda: "%d" % v[1], "gap": lambda: "%d" % (d["gap"] // 60),
                 "pool-gap": lambda: "%d" % (d["again"][0] // 60) if d["again"] else "nan",          # neither above nor below a number
                 "txs": lambda: "%d" % d["txs"],
                 "size": lambda: "%.1f" % (d["size"] / 1000.0), "fees": lambda: "%.5f" % d["fees"], "lock": lambda: d["lock"],
                 "count": lambda: "%d" % d["count"], "used": lambda: "%.0f" % d["used"]}.get(col, lambda: "%.2f" % d[col])()]
    if col == "time":
        t = time.gmtime(v[0] + st.utc_offset * 3600)
        return [time.strftime("%m-%d", t), time.strftime("%m-%d %H:%M", t)]
    if col == "vote":
        return [v[2].lower()]
    if col == "type":
        return ["x4", "evonode"] if v[3] >= 4 else ["x1", "mn", "masternode"]
    if col == "voter":
        txid, _, idx = v[5].partition("-")
        return [(txid[:12] + "-" + idx).lower(), v[5].lower()]
    name = st.names.get(v[1], "").lower()
    return [name, v[1]] if name and " " not in name else [v[1], name]


def vote_match(st, v, words):
    """Every word fits the vote: yes, no, evonode... as a whole word, anything else as a part of its date, voter or proposal.

    column:text looks for a part of that column only, column=text for the whole value, column>text and column<text compare.
    """
    text = None
    for word in words:
        own = col_word(st, word)
        if own and own[1] in "<>":
            col, how, value = own
            here = col_values(st, v, col)[0]
            try:
                here, value = float(here), float(value)
            except ValueError:                           # not two numbers: a date, a name
                pass
            if value != "" and not (here > value if how == ">" else here < value):
                return False
            continue
        if own:
            col, how, value = own
            if value and not any(value == x if how == "=" else value in x for x in col_values(st, v, col)):
                return False
            continue
        if word in FILTER_WORDS and sheet(st) == "votes":
            field, value = FILTER_WORDS[word]
            if v[field] != value:
                return False
            continue
        if text is None and sheet(st) == "table":
            text = " ".join((v["name"], v["hash"], v["status"], v["addr"], v["url"])).lower()
        elif text is None and sheet(st) != "votes":
            text = " ".join(x for c in ("height", "time", "pool", "miner") for x in col_values(st, v, c)) + " " + v[4]
        elif text is None:
            text = " ".join((time.strftime("%m-%d %H:%M", time.gmtime(v[0] + st.utc_offset * 3600)), v[5], v[1], st.names.get(v[1], ""))).lower()
        if word not in text:
            return False
    return True


def votes_shown(st):
    """The latest votes: newest first under the table, on the whole screen also filtered and sorted as chosen there."""
    if sheet(st) == "votes" and st.expand != "votes" and st.vone and st.highlight:         # only those on the selected proposal
        cache = st.vcache
        if cache is None or cache[0] is not st.recent or cache[1] != st.highlight:
            cache = st.vcache = (st.recent, st.highlight, [v for v in st.recent if v[1].startswith(st.highlight)])
        return cache[2]
    source = st.sheet_items.get(st.expand, st.recent)
    if st.expand not in SHEETS or (st.vsort == ("time", False) and not st.vfilter.strip()):
        return source
    recent, made_from = source, (st.vsort, st.vfilter, len(st.names), st.utc_offset)
    cache = st.vcache
    if cache is None or cache[0] is not recent or cache[1] != made_from:
        words = st.vfilter.lower().split()
        items = [v for v in recent if vote_match(st, v, words)] if words else recent
        _, _, by, down = next(c for c in sheet_cols(st) if c[0] == st.vsort[0])
        cache = st.vcache = (recent, made_from, sorted(items, key=lambda v: by(st, v), reverse=down != st.vsort[1]))   # equal ones: newest first
    return cache[2]


def first_vote(st):
    """Another sort or filter: start again from the top."""
    if sheet(st) == "table":
        rows, st.top = table_rows(st, st.table_from), 0
        if rows:
            st.highlight, st.nav = rows[0]["hash"], True
        return
    st.scroll[sheet(st)], st.anchor[sheet(st)], st.vsel = 0, None, None
    move_vote(st, None)


def type_filter(st, ch):
    """One typed character of the filter. True when the screen has to change."""
    if not st.expand and not st.at:                      # it belongs to the table
        with on_table(st):
            return type_filter(st, ch)
    old = st.vfilter
    if ch in (b"\r", b"\n"):
        st.typing = False
        st.vfilter = " ".join(w for w in old.split() if w[-1] not in ":=<>" or not col_word(st, w.lower()))      # a column without a text
        return True
    if ch in (b"\x7f", b"\x08"):
        st.vfilter = old[:-1]
    elif ch == b"\x15":                       # Ctrl-U
        st.vfilter = ""
    elif b" " <= ch <= b"~" and len(old) < 60:
        st.vfilter += ch.decode()
    if st.vfilter == old:
        return False
    first_vote(st)
    return True


def move_vote(st, key, step=0):
    """Move the selected vote in the latest votes list. True when it moved."""
    items = votes_shown(st)
    if not items:
        return False
    n = st.boxes.get(sheet(st), (0, 0, 1, 0))[2]
    cur = next((i for i, v in enumerate(items) if v[4] == st.vsel), None) if st.vsel else None
    if cur is None:                                  # nothing selected yet: the first line shown
        new = min(st.scroll[sheet(st)], len(items) - 1)
    elif key in ("home", "end"):
        new = 0 if key == "home" else len(items) - 1
    else:
        new = cur + {"up": -1, "down": 1, "pgup": -n, "pgdn": n}.get(key, step)
    new = max(0, min(new, len(items) - 1))
    st.vsel, st.vitem = items[new][4], items[new]
    return new != cur


def same_pool(st, older):
    """Go to the block before (or after) of the same pool, among the blocks listed. True when there is one."""
    if st.vsel is None:
        move_vote(st, None)
    items = votes_shown(st)
    b = next((x for x in items if x[4] == st.vsel), st.vitem)
    if b is None:
        return False
    near = [x for x in items if x[2] == b[2] and (x[1] < b[1] if older else x[1] > b[1])]
    if not near:
        return False
    st.vitem = (max if older else min)(near, key=lambda x: x[1])
    st.vsel, st.btop = st.vitem[4], 0
    return True


def vote_detail_key(st, k, now):
    """Keys in the details of a vote or block: up and down go to the next one, Enter, Esc or a click go back.
    A block scrolls with the wheel, PgUp, PgDn, Home and End: its transactions can be many."""
    if sheet(st) != "votes":
        step = {"pgup": -st.bpage, "pgdn": st.bpage, "home": -st.brows, "end": st.brows}.get(k)
        if k[0] == "wheel":
            step = WHEEL_STEP * k[2]
        if step is not None:
            was, st.btop = st.btop, max(0, min(st.btop + step, st.brows - st.bpage))
            return st.btop != was
        st.btop = 0                                      # another block, or back
    if isinstance(k, tuple) and k[0] == "wheel":
        return move_vote(st, None, k[2])
    if isinstance(k, tuple):
        t0 = st.clicked[1]
        st.clicked = (None, now)
        if now - t0 < DOUBLE_S:          # the second click of the double click that opened it
            return False
        st.vdetail = False
        return True
    if k in ("open", "esc"):
        st.vdetail = False
        return True
    if k in ("up", "down", "pgup", "pgdn", "home", "end"):
        return move_vote(st, k)
    if k in VIEWS:
        st.vdetail = False
        st.expand = None if st.expand == k else k
        return True
    return False


def handle_key(st, rows, k, now):
    """One key or mouse event. True when the screen has to change."""
    if k in ("older", "newer"):                          # g and G
        if st.expand in ("blocks", "superblocks"):
            return same_pool(st, k == "older")
        k = "home" if k == "older" else "end"
    if k == "seen":
        had, st.alerts = bool(st.alerts), []
        return had
    if k == "help":
        st.bare = not st.bare
        return True
    rows = table_rows(st, rows)
    if st.who:
        if k not in VIEWS:
            return who_key(st, rows, k, now)
        st.who = None
    elif k in ("voters", "silent"):
        return open_who(st, rows, k)
    was, chosen = st.expand, st.highlight
    if table_keys(st) or (k[0] == "click" and not (st.expand or st.detail or st.vdetail) and k[1] == st.vhead):
        with on_table(st):
            hit = view_key(st, k)
        if hit is not None:
            if st.vone and st.highlight != chosen:       # the votes under the table follow
                top_votes(st)
            return hit
        rows = table_rows(st, rows)                      # the filter may be over
    if k == "space":
        if st.expand or st.detail or st.vdetail or st.focus == "changes":
            k = "open"
        else:
            return switch_votes(st, rows)
    hit = view_key(st, k) if was in SHEETS and not st.vdetail else None
    if hit is None and k == "filter" and vote_keys(st) and not st.vdetail:      # from the list under the table
        st.expand, st.typing, hit = "votes", True, True
    if hit is None:
        hit = any_key(st, rows, k, now)
    if st.expand != was:
        st.typing = st.typing and st.expand in SHEETS
        st.vcol = None
        votes = st.sheets["votes"]
        if "votes" in (was, st.expand):
            differ = st.vone or votes["vsort"] != ("time", False) or votes["vfilter"].strip() or votes["vsel"] is None       # the two lists
            if st.expand == "votes" and st.vone and not st.vfilter.strip():       # open what the list under the table shows
                name = st.names.get(next((r["hash"] for r in rows if r["hash"].startswith(st.highlight or "-")), ""), "")
                if name:
                    st.vauto = "proposal=" + (name if " " not in name else st.highlight)
                    st.vfilter = st.vauto + (" " if st.typing else "")
            elif was == "votes" and votes["vfilter"].strip() == st.vauto:
                votes["vfilter"] = ""
            if differ:
                top_votes(st)
        if st.expand in SHEETS and st.vsel is None:
            move_vote(st, None)
    elif st.vone and st.highlight != chosen and not st.expand:                # another proposal: its votes from the top
        top_votes(st)
    return hit


def open_who(st, rows, k):
    """p or n: the voters of the selected proposal by address, or those who have not voted on it."""
    if st.expand or st.vdetail or not rows:
        return False
    if not any(st.highlight and r["hash"].startswith(st.highlight) for r in rows):
        st.highlight, st.nav = rows[min(st.top, len(rows) - 1)]["hash"], True        # nothing selected: the first row
    st.who, st.who_from, st.detail, st.wtop = "votes" if k == "voters" else "silent", st.detail, True, 0
    return True


def who_key(st, rows, k, now):
    """Keys on the page about the voters: up and down scroll, left and right take another proposal, p and n switch."""
    if k in ("voters", "silent"):
        st.who, st.wtop = "votes" if k == "voters" else "silent", 0
        return True
    if k in ("left", "right"):
        st.wtop = 0
        return move_selection(st, rows, "up" if k == "left" else "down")
    if k in ("open", "space", "esc") or k[0] == "click":
        if k[0] == "click":
            st.clicked = (None, now)
        st.who, st.detail = None, st.who_from
        return True
    step = {"up": -1, "down": 1, "pgup": -st.wpage, "pgdn": st.wpage, "home": -st.wrows, "end": st.wrows}.get(k)
    if k[0] == "wheel":
        step = WHEEL_STEP * k[2]
    if step is None:
        return False
    was, st.wtop = st.wtop, max(0, min(st.wtop + step, st.wrows - st.wpage))
    return st.wtop != was


def top_votes(st):
    """Another list of votes: start from its top, with the cursor on the first line when the list has the keys."""
    st.scroll["votes"], st.anchor["votes"], st.sheets["votes"]["vsel"] = 0, None, None
    if sheet(st) == "votes" and vote_keys(st):
        move_vote(st, None)


def switch_votes(st, rows):
    """The list under the table: every vote, or only those on the selected proposal."""
    if not rows:
        return False
    if not st.vone and not any(st.highlight and r["hash"].startswith(st.highlight) for r in rows):
        st.highlight, st.nav = rows[min(st.top, len(rows) - 1)]["hash"], True        # nothing selected: the first row
    st.vone = not st.vone
    top_votes(st)
    return True


def other_words(st):
    """The words of the filter: (those for anything else, those for the chosen column)."""
    words = st.vfilter.split()
    own = [w for w in words if (col_word(st, w.lower()) or ("",))[0] == st.vcol]
    return [w for w in words if w not in own], own


def only_value(st):
    """Keep the votes that have the value under the cursor in the chosen column; the same again takes that back."""
    if sheet(st) == "table":
        item = next((r for r in st.table_from if st.highlight and r["hash"].startswith(st.highlight)), None)
    else:
        item = next((v for v in votes_shown(st) if v[4] == st.vsel), None)
    if st.vcol is None or item is None or not col_values(st, item, st.vcol)[0]:
        return False
    rest, own = other_words(st)
    word = "%s=%s" % (st.vcol, col_values(st, item, st.vcol)[0])
    st.vfilter = " ".join(rest + ([word] if own != [word] else []))
    first_vote(st)
    if sheet(st) == "table":                             # the cursor stays where it is
        st.highlight = item["hash"]
    else:
        st.vsel = item[4]
    return True


def view_key(st, k):
    """Sort and filter keys of the votes on the whole screen. None when the key is for something else."""
    names = [c[0] for c in sheet_cols(st)]
    if k in ("left", "right"):
        if st.typing:
            return False
        st.vcol = names[(names.index(st.vcol or st.vsort[0]) + (1 if k == "right" else -1)) % len(names)]
        return True
    if k == "only":
        return only_value(st)
    if k[0] == "click" and k[1] == st.vhead or k == "sort" and st.vcol:
        col = st.vcol if k == "sort" else next((c[0] for c in reversed(sheet_cols(st)) if k[2] >= c[1] - 1), names[0])
        st.vsort = (col, not st.vsort[1] if col == st.vsort[0] else False)
        st.vcol = st.vcol and col
    elif k == "sort":
        st.vsort = (names[(names.index(st.vsort[0]) + 1) % len(names)], False)
    elif k == "reverse":
        st.vsort = (st.vsort[0], not st.vsort[1])
    elif k == "filter":
        st.typing = True
        if st.vcol:                                      # the text goes into the chosen column
            rest, own = other_words(st)
            st.vfilter = " ".join(rest + (own or [st.vcol + ":"]))
        return True
    elif k == "esc" and (st.typing or st.vfilter):       # the first Esc clears the filter, the next one leaves
        st.typing, st.vfilter = False, ""
    else:
        if k[0] == "click":
            st.typing = False
        return None
    first_vote(st)
    return True


def any_key(st, rows, k, now):
    if st.vdetail:
        return vote_detail_key(st, k, now)
    if isinstance(k, tuple) and k[0] == "wheel":
        name = st.expand or (None if st.detail else list_at(st, k[1]))
        if name in SHEETS and vote_keys(st):
            return move_vote(st, None, WHEEL_STEP * k[2])
        if name:
            return scroll_list(st, name, None, WHEEL_STEP * k[2])
        return move_selection(st, rows, "up" if k[2] < 0 else "down")
    if isinstance(k, tuple):
        h0, t0 = st.clicked
        vk = None if st.detail else st.vote_rows.get(k[1])
        if vk:                              # a vote: select it, a double click opens it
            st.clicked = (vk, now)
            if st.expand is None:
                st.focus = "votes"
            if vk == h0 and now - t0 < DOUBLE_S:
                st.vdetail = True
            st.vsel = vk
            st.vitem = next((v for v in votes_shown(st) if v[4] == vk), st.vitem)
            return True
        if st.expand:                       # elsewhere a click goes back; not the second click of the one that opened it
            st.clicked = (None, now)
            if now - t0 < DOUBLE_S:
                return False
            st.expand = None
            return True
        name = None if st.detail else list_at(st, k[1])
        if name:
            if k[1] == st.boxes[name][0]:       # its title: open it
                st.expand, st.clicked = name, (None, now)
            else:
                st.focus = name
            return True
        return click(st, k[1], now)
    if k in VIEWS:
        st.detail, st.expand = False, (None if st.expand == k else k)
        if st.expand in SHEETS and st.vsel is None:
            move_vote(st, None)                         # the cursor starts on the first line shown
        return True
    if k in ("tab", "backtab"):
        if st.detail:
            return False
        if st.expand:
            st.expand = VIEWS[(VIEWS.index(st.expand) + (1 if k == "tab" else -1)) % len(VIEWS)]
            if st.expand in SHEETS and st.vsel is None:
                move_vote(st, None)
            return True
        order = ["table"] + [n for n in LISTS if n in st.boxes]
        i = order.index(st.focus) if st.focus in order else 0
        st.focus = order[(i + (1 if k == "tab" else -1)) % len(order)]
        if st.focus != "votes":
            st.vsel = None
        elif st.vsel is None:
            move_vote(st, None)
        return True
    name = st.expand or (st.focus if st.focus in LISTS and not st.detail else None)
    if name is None:
        return move_selection(st, rows, k)
    if name in SHEETS and k == "open":         # the selected vote in full
        if st.vsel is None:
            move_vote(st, None)
        if st.vsel is None:
            return False
        st.vdetail = True
        return True
    if k == "open":
        st.expand = None if st.expand else name
        return True
    if k == "esc":
        if st.expand:
            st.expand = None
        else:
            st.focus = "table"
        if st.focus != "votes":
            st.vsel = None
        return True
    if k in ("up", "down", "pgup", "pgdn", "home", "end"):
        return move_vote(st, k) if name in SHEETS else scroll_list(st, name, k)
    return False


def list_window(st, name, items, key, n, sel=None):
    """The first item to show of one of the LISTS, n items at a time; a scrolled list keeps its place when newer ones come,
    and the selected item (its key `sel`) stays in view."""
    s, a = st.scroll[name], st.anchor[name]
    if s and a is not None:
        s = next((i for i, it in enumerate(items) if key(it) == a), s)
    if sel is not None:
        at = next((i for i, it in enumerate(items) if key(it) == sel), None)
        if at is not None:
            s = min(at, max(s, at - n + 1))
    s = max(0, min(s, len(items) - n))
    st.scroll[name] = s
    st.anchor[name] = key(items[s]) if s and items else None
    return s


def is_new(r, now, days):
    """Submitted in the last `days` days, by the time in the proposal itself."""
    return bool(r["created"]) and now - r["created"] < days * 86400


def visible_rows(st, rows, n):
    """The rows to draw. Until a key is used: the first n, with the highlighted one kept in view at the bottom."""
    n = max(1, n)
    st.page = n
    sel = next((i for i, r in enumerate(rows) if st.highlight and r["hash"].startswith(st.highlight)), None)
    if not st.nav:
        if sel is not None and sel >= n:
            return rows[:n - 1] + [rows[sel]]
        return rows[:n]
    if sel is not None:                                  # scroll just enough to keep the selection in the window
        st.top = min(sel, max(st.top, sel - n + 1))
    st.top = max(0, min(st.top, len(rows) - n))
    return rows[st.top:st.top + n]


PERIODS = (("1 h", 3600), ("6 h", 21600), ("24 h", 86400), ("3 d", 259200), ("7 d", 604800), ("30 d", 2592000))
STATUS_TEXT = {"FUND": "above the threshold, fits the budget", "nobudget": "above the threshold, the budget is used up",
               "later": "its payments start after the next superblock", "ended": "its payment window is over",
               "IN-TRIG": "in the leading superblock trigger", "not-in-T": "above the threshold, not in the leading trigger"}


def vote_sum(votes, outcome, since=0):
    return sum(w for t, o, w, _, _ in votes if o == outcome and t >= since)


def moved(moves, since):
    """The change of absY from then until now."""
    return sum(d for t, d in moves if t >= since)


def absy_series(moves, t0, t1, n):
    """absY at the ends of n equal steps from t0 to t1."""
    out, k, total = [], 0, 0
    for i in range(n):
        end = t0 + (t1 - t0) * (i + 1) / float(n)
        while k < len(moves) and (moves[k][0] <= end or i == n - 1):
            total += moves[k][1]
            k += 1
        out.append(total)
    return out


def absy_chart(vals, thr, rows):
    """Area chart around a zero line: (level, threshold here?, cells) per screen row; level 1 stands on zero."""
    hi, lo = float(max(vals + [thr, 1])), min(vals + [0])
    down = max(1, min(rows - 2, int(round(rows * -lo / (hi - lo))))) if lo < 0 else 0
    step = max(hi / (rows - down), -lo / float(down) if down else 0)
    out = []
    for level in range(rows - down, -down, -1):
        at_thr = (level - 1) * step < thr <= level * step + 1e-9
        cells = ""
        for v in vals:
            f = v / step - (level - 1) if level > 0 else level - v / step      # how much of this cell is filled
            if level > 0:
                ch = SPARK[min(7, int(f * 8))] if f > 0 else " "
            else:
                ch = "█" if f >= 0.75 else ("▀" if f > 0 else " ")
            cells += "─" if ch == " " and at_thr else ch
        out.append((level, at_thr, cells))
    return out


def vote_line(paint, line, outcome, *style):
    """A vote line in one style, except the word "no": it stays red."""
    text = plain(line)
    i = text.find(" no ") + 1 if outcome == "no" else 0
    if not i:
        return paint(text, *style)
    return paint(text[:i], *style) + paint("no", "red", *(("b",) if "b" in style else ())) + paint(text[i + 2:], *style)


def side_by_side(cells, tall, w):
    """Cells that fill columns of `tall` lines and width w, top to bottom, with a line between the columns."""
    cols = [cells[i:i + tall] for i in range(0, len(cells), tall)] if tall else []
    out = []
    for i in range(tall):
        line = ""
        for n, col in enumerate(cols):
            cell = col[i] if i < len(col) else ""
            line += " " + cell + (" " * max(0, w - 3 - width(plain(cell))) + " │" if n < len(cols) - 1 else "")
        out.append(line.rstrip())
    return out


def details(st, snap, r, args, paint, W, room, base):
    """The selected proposal in full, in place of the table: exactly `room` lines, the first one at screen row `base`."""
    now, thr, off, bt = snap["now"], snap["thr"], args.utc_offset, st.bt_day
    epic = paint.on and st.fx_256
    mark = (EPIC["name"],) if epic else ("magenta", "b")
    fill, track = ((EPIC["fill"],), (EPIC["track"],)) if epic else (("magenta", "b"), ("magenta",))
    day = lambda t: time.strftime("%Y-%m-%d", time.gmtime(t + off * 3600))
    stamp = lambda t: time.strftime("%m-%d %H:%M", time.gmtime(t + off * 3600))
    zone = "UTC%+g" % off if off else "UTC"
    votes = st.votes.get(r["hash"])
    s, need = r["status"], max(0, thr - r["abs"])
    good = s in ("FUND", "IN-TRIG")

    # title and the bar to the threshold
    title = "▶ %s  %s" % (table_place(st, snap["rows"], r), r["name"])
    head = [paint(title, *mark) + "   " + paint(s, "green" if good else "yellow", "b")]
    left = "absY %d of %d " % (r["abs"], thr)
    if need:
        tail = " %d%%   %d short: %d evonode or %d masternode votes" % (100 * r["abs"] // thr, need, (need + 3) // 4, need)
    else:
        tail = " %d%%   %d above" % (100 * r["abs"] // thr, r["abs"] - thr)
    if s in STATUS_TEXT:
        tail += "   " + STATUS_TEXT[s]
    bw = max(10, min(90, W - 1 - len(left) - len(tail) - 2))
    scale = max(thr * 1.3, float(r["abs"]))
    cells = bar(r["abs"] * (1.0 if st.anim is None else ease(st.anim)), thr, scale, bw)
    head.append(paint(left, "b") + "▕" + runs(cells, [fill if c == "▓" else (("b",) if c == "┃" else track) for c in cells], paint)
                + "▏" + paint(tail, "green" if not need else "yellow"))
    st.rowpos[r["hash"]] = (base + 1, len(left) + 1 + min(bw - 1, int(round(thr / scale * bw))))      # where its show starts

    # what it asks for
    n, k = r["npay"], r["kpay"]
    asks = "%s DASH" % num(r["amount"], 2)
    if n > 1:
        asks += " × %d payments = %s DASH" % (n, num(r["amount"] * n, 2))
    if s == "ended" or not n:
        turn = "no payment left"
    elif not k:
        turn = "the first payment comes after the next superblock"
    else:
        turn = "payment %d of %d falls on the next superblock" % (k, n)
    info = [("url", r["url"] or "-"), ("asks", asks),
            ("window", "%s to %s, %s" % (day(r["start"]), day(r["end"]), turn)),
            ("submitted", "%s %s, %s ago" % (day(r["created"]) + time.strftime(" %H:%M", time.gmtime(r["created"] + off * 3600)), zone,
                                             ago(now - r["created"])) if r["created"] else "-"),
            ("pays to", r["addr"]), ("hash", r["hash"]), ("collateral", r["collateral"])]
    info = [paint("  %-11s" % key, "dim") + val for key, val in info]

    # what became of its payments so far: one line of sums, then every payment
    cycles, pay = payments(st, snap["rows"], r), []
    if r["past"] or n > 1:
        tone = {"paid": ("green",), "missed": ("red",), "next": ("b",), "unclear": ("yellow",)}
        sums = []
        for label, group in (("paid", ("paid",)), ("missed", ("missed",)), ("unclear", ("unclear",)),
                             ("not looked up yet", ("?",)), ("to come", ("next", "to come"))):
            c = sum(1 for x in cycles if x[2] in group)
            if c or label in ("paid", "missed") and r["past"] and not any(x[2] == "?" for x in cycles):
                sums.append(("%d %s" % (c, label), num(c * r["amount"], 2) if c else "", tone.get(label, ()) if c else ("dim",)))
        pay = [fitting(W, *[paint("  %-11s" % "payments", "dim") + " · ".join(paint(a + (form % b if b else ""), *style) for a, b, style in sums)
                            for form in (", %s DASH", ", %s", "%.0s")])]        # a narrow screen drops the unit, then the sums
        line, year = "", day(now)[:4]
        for i, t, what in cycles:
            date = day(t)
            date, year = date[5:] if date[:4] == year else date, date[:4]        # the year where it changes
            cell = "#%d %s%s " % (i, "~" if what in ("next", "to come") else "", date)
            cell = cell.rstrip() if what == "to come" else cell + paint(what, *tone.get(what, ("dim",)))
            if line and 13 + len(plain(line)) + 3 + len(plain(cell)) > W - 1:
                pay.append(" " * 13 + line)
                line = ""
            line += (" · " if line else "") + cell
        pay.append(" " * 13 + line)
        info[3:3] = pay

    if votes is None:
        body = head + [""] + info + ["", paint("  votes not scanned yet", "dim")]
        return (body + [""] * room)[:room]

    # votes by node type, and what came in per period
    def node_row(label, evo, enabled):
        c = [sum(1 for v in votes if v[1] == o and (v[2] >= 4) == evo) for o in ("yes", "no", "abstain")]
        seen = "%d" % sum(c)
        if enabled:
            seen += " of %s enabled, %d%%" % (num(enabled), min(100, round(100.0 * sum(c) / enabled)))
        return "  %-13s %6d %6d %8d   %s" % ((label,) + tuple(c) + (seen,))
    reg, evo = st.nodes or (0, 0)
    cast = r["yes"] + r["no"]
    table = [paint("  %-13s %6s %6s %8s   %s" % ("VOTES", "yes", "no", "abstain", "voted"), "b"),
             node_row("evonode x4", True, evo), node_row("masternode", False, reg),
             "  %-13s %6d %6d %8d   %s" % ("weighted", r["yes"], r["no"], r["ab"],
                                          "%d%% of yes and no is yes" % (100 * r["yes"] // cast) if cast else "")]
    cols = [(nm, vote_sum(votes, "yes", now - sec), vote_sum(votes, "no", now - sec)) for nm, sec in PERIODS]
    cols.append(("all", vote_sum(votes, "yes"), vote_sum(votes, "no")))
    steps = st.moves.get(r["hash"], [])
    change = [moved(steps, now - sec) for _, sec in PERIODS] + [moved(steps, 0)]
    dropped = [d - (c[1] - c[2]) for c, d in zip(cols, change)]             # what older votes counted that were replaced or lost since
    line = lambda label, vals: "  %-11s" % label + "".join("%6s" % v for v in vals)
    gain = [paint(line("CAST IN", [c[0] for c in cols]), "b"),
            paint(line("yes", [c[1] or "·" for c in cols]), "green"), paint(line("no", [c[2] or "·" for c in cols]), "red"),
            line("absY", [signed(d) for d in change])]
    if any(dropped):
        gain.insert(3, paint(line("dropped", [signed(d) for d in dropped]), "yellow"))
    if W >= 128:
        table += [""] * (len(gain) - len(table))
        table = [a + " " * max(1, 69 - len(plain(a))) + "│" + b for a, b in zip(table, gain)]
    else:
        table = table + [""] + gain

    # the pace and where it leads
    born = min([r["created"] or now] + [v[0] for v in votes[:1]])
    facts = []
    if votes:
        days = {}
        for t, d in steps:
            days[day(t)] = days.get(day(t), 0) + d
        best = max(days, key=lambda d: (days[d], d)) if days else ""
        if days.get(best, 0) > 0:
            facts.append("best day %s: %+d" % (best[5:], days[best]))
        for o in ("yes", "no"):
            t = max([v[0] for v in votes if v[1] == o] or [0])
            facts.append("last %s %s" % (o, stamp(t)) if t else "no %s votes" % o)
    span = min(7 * 86400.0, now - born)
    pace = []
    if votes and span >= 86400:
        per_day = moved(steps, now - span) / (span / 86400)
        facts.insert(0, "pace %+.1f absY a day over the last %d days" % (per_day, round(span / 86400)) if span >= 172800
                     else "pace %+.1f absY a day since it was submitted" % per_day)
        cut = snap["win"] if snap["win"] > snap["h"] else snap["win"] + snap["cycle"]       # the next cutoff that can still count
        if s != "ended" and n and (cut == snap["win"] or k < n):
            t = now + (cut - snap["h"]) * bt
            moves, cycles = forecast(st, snap, r, t, now)
            if len(moves) >= FORECAST_MIN:
                low, high = (moves[int(round(q * (len(moves) - 1)))] for q in (0.2, 0.8))
                good = sum(1 for m in moves if r["abs"] + m >= thr)
                text = "  forecast for the cutoff ~%s: absY %d to %d" % (stamp(t)[:5], r["abs"] + low, r["abs"] + high)
                odds = " · above the threshold in %d of %d cases" % (good, len(moves))
                base = " (%s proposals, %s)" % ("new" if r["created"] > max(st.cuts.values()) else "carried-over",
                                                "last cycle" if cycles == 1 else "%d cycles" % cycles)
                pace = [paint(fitting(W, text + odds + base, text + odds, text), "green" if good * 2 > len(moves) else "yellow")]
    who = voters(st, r, now)
    if who and who["yes"]:
        top = who["yes"][0][0]
        text = "yes from %d voting addresses, the largest %d of %d (%d%%)" % (len(who["yes"]), top, r["yes"], round(100.0 * top / max(1, r["yes"])))
        silent = "weight %s voted elsewhere lately, but not here" % num(sum(g[0] for g in who["silent"]))
        pace.append(fitting(W, "  " + text + " · " + silent, "  " + text))
    again = {short_hash(v[3]) for v in votes or ()}
    gone = [v for v in st.recent if v[2] == "LOST" and v[1] == r["hash"] and short_hash(v[5]) not in again]
    if gone:
        sums = " · ".join("%s %d" % (o, n) for o in ("yes", "no", "abstain") for n in [sum(v[3] for v in gone if v[6] == o)] if n)
        why = ", ".join("%d %s" % (n, LOST_WHY[k][n > 1]) for k in LOST_WHY for n in [sum(1 for v in gone if v[7] == k)] if n)
        pace.append(paint(fitting(W, "  lost and not cast again: %s (nodes: %s; last seen %s)" % (sums, why, stamp(gone[0][0])), "  lost and not cast again: " + sums), "yellow"))
    facts = ["  " + " · ".join(facts)] + pace if facts else []

    # fit: drop the least important parts first, then let the chart and the vote list grow
    per_line = max(1, (W - 1) // 56)
    show_chart = len(votes) > 1
    show_list = bool(votes)
    size = lambda: len(head) + 1 + len(info) + 1 + len(table) + len(facts) + (7 if show_chart else 0) + (4 if show_list else 0)
    every = info
    if size() > room:
        info = info[:5 + len(pay)]
    if size() > room:
        show_list = False
    if size() > room:
        info = info[:3 + len(pay)]
    if size() > room:
        show_chart = False
        info = every[:max(3 + min(1, len(pay)), len(info) + room - size())]        # the lines that the chart doesn't need
    extra = max(0, room - size())
    lines = -(-len(votes) // per_line) if show_list else 0       # what the whole list would need
    if show_chart:
        tall = min(extra, 5)
        tall += min(max(0, extra - tall - max(0, lines - 2)), 6)
        extra -= tall
    body = head + [""] + info + [""] + table + facts
    if show_chart:
        cw = max(10, W - 10)
        vals = absy_series(steps, born, now, cw)
        body += ["", paint("ABSY SINCE IT WAS SUBMITTED", "b") + paint("  (rebuilt from the times of the votes; line = threshold %d)" % thr, "dim")]
        thr_s = (EPIC["thr"],) if epic else ("yellow",)
        for level, at_thr, cells in absy_chart(vals, thr, 4 + tall):
            label = str(thr) if at_thr else ("0" if level == 1 else "")
            body.append(paint("%6s │" % label, "dim")
                        + runs(cells, [thr_s if c == "─" else (fill if level > 0 else ("red",)) for c in cells], paint))
        fmt = "%m-%d" if now - born >= 3 * 86400 else "%d %H:%M"
        ticks = max(1, cw // 16)
        axis = "".join(("└" + time.strftime(fmt, time.gmtime(born + (now - born) * i / float(ticks) + off * 3600))).ljust(cw // ticks)
                       for i in range(ticks))
        body.append(paint(" " * 7 + axis, "dim"))
    if show_list:
        body += ["", paint("LATEST VOTES ON IT", "b") + paint("  (newest first; time signed in the vote, %s)" % zone, "dim")]
        left_over = max(1, room - len(body))
        pick = votes[::-1][:left_over * per_line]
        tall = -(-len(pick) // per_line)
        cells = []
        for t, o, w, voter, vk in pick:
            new = now - st.seen.get(vk, 0.0) < FRESH_S
            txid, _, idx = voter.partition("-")
            cell = "%s %s  %s %-13s %s" % ("●" if new else " ", stamp(t),
                                           paint("%-7s" % clean(o), *(("green",) if o == "yes" else (("red",) if o == "no" else ("dim",)))),
                                           "evonode x4" if w >= 4 else "masternode", clean(txid)[:12] + "…-" + clean(idx))
            cells.append(vote_line(paint, cell, o, "b", "yellow") if new else cell)
        body += side_by_side(cells, tall, 56)
    return (body + [""] * room)[:room]


def footer(st, snap, args, paint, W):
    hint = ""
    if st.bare and st.keys and not getattr(args, "frames", False):
        keys = (("Enter", "keeps the filter"), ("Esc", "clears it")) if st.typing else (("h", "shows the keys"),)
        hint = "   ".join(paint(k, "b", "cyan") + " " + what for k, what in keys) + paint(" · ", "dim")
    return clip_ansi(hint + (paint(st.note, "yellow", "b") + paint(" · ", "dim") if st.note else "") + paint("updated %s · %s · refresh %d s · 1h/6h scan every %d s · read-only%s"
                           % (hms(snap["now"], args.utc_offset), zmq_status(st), args.interval, args.tempo_every,
                              "" if getattr(args, "frames", False) else "" if st.keys else " · Ctrl-C quits"), "dim"), W - 1)


OURS = re.compile(r"\S*c2pool\S*(?: \d+%)?", re.I)


def purple(line, code):
    """The line with every word about c2pool in one colour; a cell with a background (the selected row) keeps its own."""
    cells = cells_of(line)
    text, at = "", []                                    # a wide character has a second, empty cell
    for i, (ch, _) in enumerate(cells):
        text += ch
        at += [i] * len(ch)
    for m in OURS.finditer(text):
        for i in at[m.start():m.end()]:
            own = cells[i][1] or ""
            if "48;5" not in own and "7" not in own.split(";"):
                cells[i] = (cells[i][0], code)
    return line_of(cells)


def finish(st, snap, args, paint, out, W, H):
    """Fit the lines to the screen, add the footer and play the running animation over them."""
    out = [clip_ansi(l, W - 1) for l in out[:max(1, H - 1)]]
    if paint.on:
        out = [purple(l, EPIC["name"] if st.fx_256 else "35;1") if "c2pool" in l.lower() else l for l in out]
    out.append(footer(st, snap, args, paint, W))
    if st.anim is not None and st.fx_kinds:
        if st.fx_plan is None:
            st.fx_plan = plan_fx(st.fx_kinds, st, W, len(out), repr(st.fx_kinds))
        if paint.on:
            out = snake_fx(out, st.fx_plan, st.anim, W, st.fx_256)
            out = pacman_fx(out, st.fx_plan, st.anim, W, st.fx_256)
        out = overlay(out, st.fx_plan, st.anim, paint, W, st.fx_256)
        if paint.on:
            out = flash(out, st.fx_plan, st.anim, st.fx_kinds, W, st.fx_256)
    return out


def fitting(W, *texts):
    """The first text that fits the screen, else the last one (it will be cut)."""
    return next((t for t in texts if width(plain(t)) < W), texts[-1])


def key_help(st, args):
    """The keys that work on this screen, the most useful ones first: (key, what it does)."""
    back = [("Enter/Esc", "back")]
    move, ends = [("PgUp/PgDn", "page")], [("Home/End", "first/last")]
    lists = [("c", "changes"), ("v", "all votes"), ("b", "blocks"), ("B", "superblocks")]
    pool = ("g/G", "older/newer block of this pool")
    if st.typing:
        return [("Enter", "keep the filter"), ("Esc", "clear it"), ("Backspace", "delete"), ("Ctrl-U", "empty"), ("↑/↓", "select")]
    if st.vdetail:
        out = [("↑/↓", "other votes")] + back + move + ends + lists
        if sheet(st) != "votes":
            out = [("↑/↓", "other blocks"), pool, ("PgUp/PgDn", "scroll")] + back + [("Home/End", "top/bottom")] + lists
    elif st.expand in SHEETS:
        noun, letter = ("vote", "v") if st.expand == "votes" else ("block", "b" if st.expand == "blocks" else "B")
        others = [x for x in lists if x[0] != letter]
        only = [("=", "only this %s" % ("day" if st.vcol == "time" else st.vcol))] if st.vcol else []
        out = [("↑/↓", "select"), ("Enter", "open the " + noun)] + ([pool] if noun == "block" else []) + [("←/→", "column"), ("s", "sort by it" if st.vcol else "sort by the next column"),
               ("r", "reverse")] + only + [("/", "change the filter" if st.vfilter else "filter")]
        out += ([("Esc", "clear the filter"), (letter, "back")] if st.vfilter else [("Esc/" + letter, "back")]) + others + [("Tab", "next list")] + move + ends
    elif st.expand:
        out = [("↑/↓", "scroll")] + back + lists[1:] + [("Tab", "next list")] + move + ends
    elif st.detail and st.who:
        out = [("↑/↓", "scroll"), ("←/→", "other proposals"), ("n", "who has not voted") if st.who == "votes" else ("p", "votes by address")]
        out += back + move + ends + lists
    elif st.detail:
        out = [("↑/↓", "other proposals"), ("p", "votes by address"), ("n", "who has not voted")] + back + move + ends + lists
    else:
        votes = ("Space", "votes on all proposals" if st.vone else "votes on this proposal only")
        if st.focus == "votes":
            out = [("↑/↓", "select"), ("Enter", "open the vote"), votes, ("/", "filter"), ("v", "whole screen"), ("Esc", "table"),
                   ("Tab", "next list"), lists[0]] + lists[2:] + move + ends
        elif st.focus == "changes":
            out = [("↑/↓", "scroll"), ("Enter", "whole screen"), ("Esc", "table"), ("Tab", "next list")] + lists[1:] + move + ends
        else:
            with on_table(st):
                col, words, moved = st.vcol, st.vfilter, st.nav or st.vsort != ("rank", False)
            out = [("↑/↓", "select"), ("Enter", "details"), ("p", "votes by address"), ("n", "who has not voted"), votes, ("←/→", "column"),
                   ("s", "sort by it" if col else "sort by the next column"), ("r", "reverse")] + ([("=", "only this " + col)] if col else [])
            out += [("/", "change the filter" if words else "filter")] + ([("Esc", "clear the filter" if words else "reset")] if words or moved else [])
            out += [("Tab", "to the lists")] + lists + move + ends
    if st.alerts:
        out = [("a", "clear the alert" + "s" * (len(st.alerts) > 1))] + out
    if not args.no_anim:
        out = [("Esc", "end the show")] + [(x[0].replace("/Esc", "").replace("Esc/", ""), x[1]) for x in out if x[0] != "Esc"] if st.anim is not None else out + [("f", "show")]
    if st.mouse:
        inside = st.detail or st.vdetail or st.expand == "changes"
        out += ([("Click", "back")] if inside else [("Click", "select"), ("Double click", "open")]) + [("Wheel", "scroll"), ("Shift/Option+drag", "copy text")]
    return out


def key_bar(st, args, paint, W, H):
    """The lines at the bottom with every key that works now. What has no room is left out from the end, never q."""
    if not st.keys or getattr(args, "frames", False):            # viewers of a stream can't press a key
        return []
    if st.bare:                                                  # the footer says how to get them back
        return []
    items, most = key_help(st, args), max(1, min(3, H // 12))
    last = [] if st.typing else [("h", "hide the keys"), ("q", "quit")]      # typed, they go into the filter
    while True:
        lines, at = [""], 0
        for key, what in items + last:
            w = len(key) + 1 + len(what)
            if at and at + 3 + w > W - 1:
                lines.append("")
                at = 0
            lines[-1] += ("   " if at else "") + paint(key, "b", "cyan") + " " + what
            at += (3 if at else 0) + w
        if len(lines) <= most or not items:
            return lines[:most]
        items = items[:-1]


def render(st, snap, args, paint, err=""):
    """The whole screen: the page and under it the keys."""
    W, H = shutil.get_terminal_size((140, 45))
    bar = key_bar(st, args, paint, W, H)
    return page(st, snap, args, paint, err, W, H - len(bar)) + bar


def page(st, snap, args, paint, err, W, H):
    off = args.utc_offset
    now = snap["now"]
    h = snap["h"]
    bt = st.bt_day
    out = []

    title = paint("DASH GOVERNANCE LIVE", "b", "cyan")
    clock = (("%s (UTC%+g)   " % (hms(now, off), off)) if off else "") + time.strftime("%H:%M:%S UTC", time.gmtime(now))
    out.append(fitting(W, title + "   %s   height %s   avg block %.0f s (last 48) / %.0f s (last 576)" % (clock, num(h), st.bt, bt),
                       title + "  %s  height %s  block %.0f s" % (clock, num(h), bt),
                       title + "  " + num(h)))
    lw = snap["win"] - h
    ls = snap["sb"] - h
    at = lambda blocks: time.strftime("%m-%d %H:%M", time.gmtime(now + blocks * bt + off * 3600))
    sb_txt = "next SB %s in %s blocks (~%s, ~%s)" % (num(snap["sb"]), num(ls), dur(ls * bt), at(ls))
    if lw > 0:
        col = ("yellow", "b")
        when = at(lw) if lw * bt > 43200 else hm(now + lw * bt, off)       # further away than half a day: with the date
        w_txt = ("CUTOFF (trigger) %s: %s blocks, ~%s, at ~%s" % (num(snap["win"]), num(lw), dur(lw * bt), when)
                 + (" (recent pace ~%s)" % hm(now + lw * st.bt, off) if lw * bt <= 43200 else ""),
                 "CUTOFF in %s blocks (~%s)" % (num(lw), when), "CUTOFF -%s" % num(lw))
    else:
        col = ("magenta", "b")
        w_txt = ("trigger window OPEN since %s (%s blocks ago)" % (num(snap["win"]), num(-lw)), "trigger window OPEN", "OPEN")
    out.append(fitting(W, sb_txt + "   " + paint(w_txt[0], *col), sb_txt + "   " + paint(w_txt[1], *col),
                       "SB in %s blocks (~%s)  " % (num(ls), at(ls)) + paint(w_txt[1], *col),
                       "SB in %s  " % num(ls) + paint(w_txt[2], *col)))
    free = snap["budget"] - snap["alloc"]
    fresh = {r["hash"] for r in snap["rows"] if is_new(r, now, args.new_days)}
    count = "%d%s" % (len(snap["rows"]), " (%d new)" % len(fresh) if fresh else "")
    out.append(fitting(W, "budget %s  allocated %s  free %s   threshold %d   proposals %s   triggers %d   votes %s   run since %s UTC"
                       % (num(snap["budget"], 2), num(snap["alloc"], 2), num(free, 2), snap["thr"], count,
                          len(snap["trigs"]), num(snap["votes"]), hm(st.start, 0)),
                       "budget %s  free %s   threshold %d   proposals %s   triggers %d"
                       % (num(snap["budget"]), num(free), snap["thr"], count, len(snap["trigs"])),
                       "threshold %d  free %s" % (snap["thr"], num(free))))
    mtxt, short = [], []
    if st.blk_miner:
        who = paint(tag_text(st, st.blk_miner[1]) or "(no coinbase text)", "cyan", "b")
        mtxt.append("block %s mined by %s" % (num(st.blk_miner[0]), who))
        short.append("block by " + who)
    if st.sb_miner:
        who = paint(tag_text(st, st.sb_miner[1]) or "(no coinbase text)", "yellow", "b")
        mtxt.append("last superblock %s mined by %s" % (num(st.sb_miner[0]), who))
        short.append("last SB by " + who)
    out.append(fitting(W, "   ·   ".join(mtxt), " · ".join(short)))
    if st.tempo_tot:
        c1, y1, n1, c6, y6, n6 = st.tempo_tot
        votes = ("votes cast, all proposals: last 1 h %d (weighted yes %d / no %d)   last 6 h %d (yes %d / no %d)   scanned %s"
                 % (c1, y1, n1, c6, y6, n6, hm(st.tempo_at, off)))
        out.append(fitting(W, votes + ("   vote rate 3 h ▕%s▏" % paint(vu(st.rate), "green") if any(st.rate or ()) else ""), votes,
                           "votes 1 h: %d (yes %d / no %d)   6 h: %d (yes %d / no %d)" % (c1, y1, n1, c6, y6, n6),
                           "votes 1 h: %d  6 h: %d" % (c1, c6)))
    else:
        out.append("")
    if err:
        out.append(paint(err, "red", "b"))
    if st.alerts and st.keys and not getattr(args, "frames", False):       # viewers of a stream can't clear it
        when, text, colour = st.alerts[-1]
        head, more = "⚠ %s " % hm(when, off), "   +%d earlier" % (len(st.alerts) - 1) if len(st.alerts) > 1 else ""
        more += "   a clears" if st.bare else ""
        out.append(paint(head + trunc(text, max(8, W - 1 - width(head) - len(more))) + more, colour, "b"))
    if H >= 30 and W >= 100:
        out.extend(panel(st, snap, args, paint, W, lw, ls, bt, off))
    out.append(banner(st.fx_label or "◆ NEW BLOCK %s ◆" % num(h), st.anim, W, paint) if st.anim is not None else "")

    st.boxes, st.vote_rows, st.vhead, st.utc_offset = {}, {}, None, args.utc_offset
    st.view = "vote" if st.vdetail else (st.who if st.who and st.detail else "details" if st.detail else (st.expand or ""))
    if st.vdetail:
        st.rowpos.clear()
        st.lines = {}
        out.extend((vote_details if sheet(st) == "votes" else block_details)(st, snap, args, paint, W, max(1, H - 1 - len(out))))
        return finish(st, snap, args, paint, out, W, H)
    if st.detail:
        sel = next((r for r in snap["rows"] if st.highlight and r["hash"].startswith(st.highlight)), None)
        if sel is not None:
            st.rowpos.clear()
            if st.who:
                out.extend(who_page(st, snap, sel, args, paint, W, max(1, H - 1 - len(out))))
                return finish(st, snap, args, paint, out, W, H)
            out.extend(details(st, snap, sel, args, paint, W, max(1, H - 1 - len(out)), len(out)))
            return finish(st, snap, args, paint, out, W, H)
        st.detail, st.who, st.view = False, None, st.expand or ""       # it is gone from the node's list: back to the table
    if st.expand:
        st.rowpos.clear()
        st.lines = {}
        out.extend(list_box(st, snap, args, paint, W, st.expand, max(1, H - 2 - len(out)), len(out), full=True))
        return finish(st, snap, args, paint, out, W, H)

    name_w, tempo_cols, poll_col, spark_w = layout(W)
    fixed = 4 + name_w + (48 if poll_col else 42) + (18 if tempo_cols else 0) + 11
    bar_w = max(0, W - fixed - (spark_w + 1 if spark_w else 0) - 1)
    if bar_w < 8:
        bar_w = 0
    scale = float(max([snap["thr"] * 1.3] + [r["abs"] for r in snap["rows"]]))

    with on_table(st):
        chosen, (by, back), words = st.vcol, st.vsort, st.vfilter
    if (words or (st.typing and not st.expand)) and st.anim is None:       # in the empty line above the titles
        found = "  %d of %d proposals  " % (len(table_rows(st, snap["rows"])), len(snap["rows"]))
        text = paint("  FILTER ", "b", "cyan") + paint(words, "b", "yellow") + (paint("▏", "b") if st.typing else "") + paint(found, "cyan")
        out[-1] = fitting(W, text + ("words: a part of a name, hash, status, address or url; or a column: absy>300  no<50  status:short" if st.typing else ""), text)
    st.vhead, hdr, at = len(out), "", 0
    st.table_at = {}
    for name, size, right in (("rank", 3, True), ("proposal", name_w, False), ("dash", 8, True), ("pays", 5, True), ("absy", 5, True), ("yes", 5, True),
                              ("no", 4, True), ("ab", 3, True), ("run", 5, True), ("poll", 5 * poll_col, True), ("1h", 8 * tempo_cols, True),
                              ("6h", 8 * tempo_cols, True), ("status", 9, False), ("trend", spark_w, False)):
        if name == "trend":
            text = "absY vs threshold ┃ %d" % snap["thr"] if bar_w else ""
            hdr += paint(" " + trunc(text, bar_w).ljust(bar_w) if bar_w else " ", "b")
            at += 1 + bar_w
        if not size:
            continue
        _, title, _, big = next(c for c in TABLE_COLS if c[0] == name)
        title = "%dh Δ trend" % TREND_H if name == "trend" else title
        mark = ("▼" if big != back else "▲") if name == by and (by, back) != ("rank", False) else ""
        title = mark + title if right else title + (" " + mark if mark else "")
        gap = " " if at else ""
        style = ("b", "cyan", "rev") if name == chosen else (("b", "cyan") if mark else ("b",))
        pad = " " * (size - width(title)) if name != "trend" else ""
        hdr += gap + (pad if right else "") + paint(title, *style) + ("" if right else pad)
        st.table_at[name] = at + 1 if at else 0
        at += len(gap) + max(size, width(title))
    out.append(clip_ansi(hdr, W - 1))

    trig_lines = []
    if snap["trigs"]:
        trig_lines.append("")
        trig_lines.append(paint("TRIGGERS for superblock %s (leading first)" % num(snap["sb"]), "magenta", "b"))
        for i, t in enumerate(snap["trigs"][:3]):
            ours = any(p.startswith(st.highlight) for p in t["props"]) if st.highlight else False
            paid = "pays %d, %s DASH" % (len(t["props"]), num(t["total"], 2))
            for long in (True, False):      # a narrow screen gets the short wording
                text = "  %d) %s  absY %d" % (i + 1, t["hash"][:8], t["abs"])
                text += " (yes %d / no %d)  poll %s  %s" % (t["yes"], t["no"], signed(t["dpoll"]), paid) if long else "  " + paid
                if st.highlight:
                    word = ("highlighted proposal %s" % ("INCLUDED" if ours else "NOT included")) if long else "highlighted: %s" % ("in" if ours else "NOT in")
                    text += "   " + paint(word, "green" if ours else "red", "b")
                if len(plain(text)) < W:
                    break
            trig_lines.append(text)
            names = ", ".join(st.names.get(p, p[:8]) for p in t["props"])
            trig_lines.append("     " + trunc(names, W - 6))

    ev_min = 6
    room = H - len(out) - 1 - len(trig_lines) - (ev_min + 2) - 1
    maxrows = args.rows if args.rows else max(5, room)
    rows = table_rows(st, snap["rows"])
    shown = visible_rows(st, rows, maxrows)
    st.rowpos.clear()           # only the rows on screen can carry a show

    epic = paint.on and st.fx_256
    for r in shown:
        i = r["rank"]
        hl = bool(st.highlight) and r["hash"].startswith(st.highlight)
        home = not hl and bool(st.home) and r["hash"].startswith(st.home)
        s = r["status"]
        tp = st.tempo.get(r["hash"])
        dim = s in ("later", "ended")
        if s in ("FUND", "IN-TRIG"):
            sc = ("green", "b")
        elif s in ("nobudget", "not-in-T"):
            sc = ("yellow", "b")
        elif s.startswith("short"):
            sc = ("yellow",) if (r["abs"] >= snap["thr"] - 30) else ("red",)
        else:
            sc = ("dim",)
        base = ("dim",) if dim else ()
        fill, track, thr_s, trend_s = sc, tuple(x for x in sc if x != "b") or ("dim",), ("b",), ("dim",)   # ░ without bold
        if hl and epic:
            sc = (EPIC["ok"],) if s in ("FUND", "IN-TRIG") else ((EPIC["text"],) if dim else (EPIC["warn"],))
            base, fill, track, thr_s, trend_s = [(EPIC[k],) for k in ("text", "fill", "track", "thr", "trend")]
        elif home and epic:     # another row is selected: the --highlight row stays purple, without the background
            sc = (EPIC["ok"],) if s in ("FUND", "IN-TRIG") else ((EPIC["name"],) if dim else (EPIC["warn"],))
            base, fill, track, thr_s, trend_s = [(EPIC[k],) for k in ("name", "track", "track", "thr", "track")]
        elif hl or home:
            base, fill, track, trend_s = ("magenta", "b"), ("magenta", "b"), ("magenta",), ("magenta",)
        name = paint("%-*s" % (name_w, trunc(r["name"], name_w)), *base)
        if r["hash"] in fresh:
            name = paint("NEW", "b", "green") + paint(" %-*s" % (name_w - 4, trunc(r["name"], name_w - 4)), *base)
        pays = "%d/%d" % (r["kpay"], r["npay"]) if r.get("npay", 1) > 1 else "·"
        nums = " %8s %5s %5d %5d %4d %3d %5s" % ("%.2f" % r["amount"] if r["amount"] < 100000 else "%.0f" % r["amount"],
                                             pays, r["abs"], r["yes"], r["no"], r["ab"], signed(r["drun"]))
        if poll_col:
            nums += " %5s" % signed(r["dpoll"])
        age = now - st.pulse.get(r["hash"], -1e9)
        ns = ("yellow", "b") if age < FRESH_S else (("yellow",) if age < RECENT_S else base)
        line = paint(("▶%2d " if hl else "%3d ") % i, *(base if hl else ())) + name + paint(nums, *ns)
        if tempo_cols:
            line += paint(" %8s %8s" % (yn(tp[0], tp[1]) if tp else "…", yn(tp[2], tp[3]) if tp else "…"), *(base if home else ()))
        line += " " + paint("%-9s" % s, *sc) + " "
        st.rowpos[r["hash"]] = (len(out), len(plain(line)) + (min(bar_w - 1, int(round(snap["thr"] / scale * bar_w))) if bar_w else 0))
        if bar_w:
            g = 1.0 if st.anim is None else ease(st.anim)
            cells = bar(r["abs"] * g, snap["thr"], scale, bar_w)
            line += runs(cells, [fill if c == "▓" else (thr_s if c == "┃" else track) for c in cells], paint)
        if spark_w:
            series = st.trend.get(r["hash"])
            if series:
                seg = "%+4d " % (series[-1] - series[0]) + spark(series, TREND_N)
            else:
                seg = "     " + spark(list(st.hist.get(r["hash"], [])), TREND_N)
            if st.anim is not None:
                n = int(len(seg) * ease(st.anim))
                seg = seg[:n] + " " * (len(seg) - n)
            line += " " + paint(seg, *trend_s)
        if hl and epic:     # a purple background under the whole row; the colours above it stay
            cells = cells_of(line)
            cells += [(" ", "")] * (W - 1 - len(cells))
            line = line_of([(ch, EPIC["row"] + ";" + (code or EPIC["text"])) for ch, code in cells])
        out.append(line)
    st.lines = {pos[0]: hh for hh, pos in st.rowpos.items()}
    if not rows and words:
        out.append("    no proposal matches the filter")
    if len(rows) > len(shown):
        first = st.top if st.nav else 0
        above, below = first, len(rows) - len(shown) - first
        news = lambda part: " (%d new)" % n if (n := sum(1 for r in part if r["hash"] in fresh)) else ""
        more = " · ".join(x for x in ("▲ %d more above%s" % (above, news(rows[:first])) if above > 0 else "",
                                      "▼ %d more below%s" % (below, news([r for r in rows[first:] if r not in shown])) if below > 0 else "") if x)
        more = "    " + more + ("   " if more else "")
        if not st.keys and not getattr(args, "frames", False):      # viewers of a stream can't change the size
            more += "(use --rows or a taller terminal)"
        out.append(paint(trunc(more.rstrip(), W - 1), "dim"))

    out.extend(trig_lines)

    out.append("")
    room = max(ev_min, H - len(out) - 2)
    evs = list(st.events)[::-1]
    if evs or st.focus == "changes":
        n = min(max(1, len(evs)), max(2, room // 2 - 1, min(4, room - 4) if st.since else 0))
        out.extend(list_box(st, snap, args, paint, W, "changes", n, len(out)))
        room -= n + 1
    out.extend(list_box(st, snap, args, paint, W, "votes", max(1, room - 1), len(out)))
    return finish(st, snap, args, paint, out, W, H)


LIST_TEXT = {"changes": ("CHANGES SEEN THIS SESSION", "CHANGES"), "votes": ("LATEST VOTES on the network", "LATEST VOTES"),
             "blocks": ("RECENT BLOCKS", "RECENT BLOCKS"), "superblocks": ("SUPERBLOCKS", "SUPERBLOCKS")}


def list_items(st, name):
    """The items of one of the LISTS, newest first, and what keeps an item's place in it."""
    if name == "changes":
        return list(st.events)[::-1], lambda e: e[:2]
    return votes_shown(st), lambda v: v[4]


def list_line(st, snap, args, paint, name, item, full, W):
    """One item of a list; `full` is the list on the whole screen."""
    now, off = snap["now"], args.utc_offset
    hl_name = (EPIC["name"],) if paint.on and st.fx_256 else ("magenta", "b")
    if name in ("blocks", "superblocks"):
        return block_line(st, item, name, off, paint, hl_name)
    stamp = lambda t: time.strftime("%m-%d %H:%M" + (":%S" if name == "changes" else ""), time.gmtime(t + off * 3600))
    if name == "changes":
        ts, txt, hh = item[:3]
        if st.highlight and hh.startswith(st.highlight):
            txt = paint(txt, *hl_name)
        elif len(item) > 3:
            txt = paint(txt, *item[3])
        return "  %s  %s" % (stamp(ts) if full else stamp(ts)[:11] if ts < st.start - 60 else hm(ts, off), txt)
    t, hh, outc, w, vk, voter = item[:6]
    day = lambda x: int((x + off * 3600) // 86400)      # under the table: a vote of another day shows its date
    when = stamp(t) if full or (t < now and day(t) != day(now)) else hm(t, off) if t > now else "today " + hm(t, off)
    txid, _, idx = voter.partition("-")
    chars = 12 if full or W >= 100 else 8       # of the voter's transaction id: a narrow screen keeps room for the proposal
    kind = "%-10s  %s" % ("evonode" if w >= 4 else "masternode", (clean(txid)[:chars] + "…-" + clean(idx)).ljust(chars + 4))
    if outc == "RETURN":        # a node back from a PoSe ban, at the time this script saw it
        age = now - t
        what = "back from a PoSe ban%s" % (", votes on %d proposal%s" % (item[6], "s" if item[6] > 1 else "") if item[6] else "")
        vl = "%s %-*s  %-7s %-2s %s  %s" % ("●" if age < FRESH_S else "↺", 18 if full else 12, when,
                                              outc, "x%d" % w, kind, what)
        return " " + paint(vl, *(("b", "green") if age < RECENT_S else ("green",)))
    if outc == "LOST":          # a vote that the node dropped, at the time this script saw that
        vl = "✕ %-*s  %-7s %-2s %s  %s" % (18 if full else 12, when, outc, "x%d" % w, kind, st.names.get(hh, hh[:8]))
        return " " + paint(vl + "  was %s, node %s" % (item[6], LOST_WHY[item[7]][0]), *(("b", "yellow") if now - t < RECENT_S else ("yellow",)))
    oc = paint("%-7s" % outc, *(("green",) if outc == "yes" else (("red",) if outc == "no" else ("dim",))))
    nm = st.names.get(hh, hh[:8])
    nm = paint(nm, *hl_name) if (st.highlight and hh.startswith(st.highlight)) else nm
    # A voter may sign a time ahead of ours (Dash Core accepts up to 1 h); mark it instead of showing it as plain.
    ahead = int(t - now) // 60
    tt = "%-*s" % (18 if full else 12, when + (" (+%dm)" % ahead if ahead >= 1 else ""))
    tt = paint(tt, "yellow") if ahead >= 1 else tt
    age = now - st.seen.get(vk, 0.0)
    vl = "%s %s  %s %-2s %s  %s" % ("●" if age < FRESH_S else " ", tt, oc, "x%d" % w, kind, nm)
    if age < FRESH_S:
        vl = vote_line(paint, vl, outc, "b", "yellow")
    elif age >= RECENT_S:
        vl = vote_line(paint, vl, outc, "dim")
    return " " + vl


def block_line(st, b, name, off, paint, ours):
    """One line of the blocks or superblocks; one mined by c2pool is purple as a whole."""
    if b[2] == "c2pool" and ours:
        return paint(plain(block_line(st, b, name, off, paint, None)), *ours)
    d = b[5]
    t = time.gmtime(b[0] + off * 3600)
    pool = b[2][:14].ljust(14)
    if name == "blocks":
        gap = gap_text(d["gap"]).rjust(7)
        return "   %-8d  %s  %s  %8s   %s  %5d   %7.1f kB  %.5f  %s   %s" % (
            b[1], time.strftime("%m-%d %H:%M:%S ", t), paint(gap, "yellow") if d["gap"] >= 600 else gap, gap_text(d["again"][0]) if d["again"] else "-", pool, d["txs"], d["size"] / 1000.0, d["fees"],
            paint("no   ", "yellow") if d["lock"] == "no" else "yes  ", d["miner"])
    used = "%5.1f%%" % d["used"]
    return "   %-8d  %s   %5s   %9s   %9s   %s   %9s   %s  %s" % (
        b[1], time.strftime("%Y-%m-%d %H:%M", t), d["count"] if d["count"] >= 0 else "?", num(d["paid"], 2), num(d["budget"], 2),
        paint(used, "green") if d["used"] >= 95 else used, num(d["unused"], 2), pool, d["miner"])


def block_sums(name, items, room):
    """What the lines of a block list come to: pools by share, or the money paid."""
    if not items:
        return "-"
    pools = {}
    for b in items:
        pools[b[2]] = pools.get(b[2], 0) + 1
    if name == "blocks":
        gaps, what = sorted(b[5]["gap"] for b in items), "gap"
        own = sorted(b[5]["again"][0] for b in items if b[5]["again"])
        if len(pools) == 1 and own:                      # filtered by a pool: how often that one finds a block
            gaps, what = own, "pool-gap"
        out = "%s blocks · %s median %.1f min, longest %.0f min" % (num(len(items)), what, gaps[len(gaps) // 2] / 60.0, gaps[-1] / 60.0)
        out += " · fees %.4f DASH" % sum(b[5]["fees"] for b in items)
    else:
        paid, budget = sum(b[5]["paid"] for b in items), sum(b[5]["budget"] for b in items)
        out = "%d superblocks paid %s of %s DASH (%.0f%%)" % (len(items), num(paid), num(budget), 100.0 * paid / max(1e-9, budget))
    for pool, n in sorted(pools.items(), key=lambda x: (-x[1], x[0])):
        more = " · %s %d%%" % (pool, round(100.0 * n / len(items)))
        if width(out + more) > room:
            break
        out += more
    return out


def block_details(st, snap, args, paint, W, room):
    """The selected block in full, with its payouts and transactions: exactly `room` lines, the title stays while the rest scrolls."""
    off, items = args.utc_offset, votes_shown(st)
    pos = next((i for i, b in enumerate(items) if b[4] == st.vsel), None)
    b = items[pos] if pos is not None else st.vitem
    if b is None:
        return ["  no block selected"] + [""] * (room - 1)
    d, big = b[5], sheet(st) == "superblocks"
    row = lambda k, v: paint("  %-11s" % k, "dim") + v
    out = [paint("▶ %s %s" % ("superblock" if big else "block", num(b[1])), "b", "cyan") + ("   %d of %d" % (pos + 1, len(items)) if pos is not None else "   no longer in the list"), "",
           row("hash", b[4]), row("previous", d["prev"]),
           row("time", time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(b[0] + off * 3600)) + (" UTC%+g" % off if off else " UTC") + ", %s ago" % ago(max(0, snap["now"] - b[0]))
               + ("" if big else ", %d s after the block before" % d["gap"])),
           row("pool", b[2] + ("" if big else ", its block before: %s, %s and %d block%s earlier" % (
               num(b[1] - d["again"][1]), gap_text(d["again"][0]), d["again"][1], "" if d["again"][1] == 1 else "s") if d.get("again") else ", no earlier block of it in the list")),
           row("coinbase", d["miner"]),
           row("content", "%s transactions, %s bytes, fees %.8f DASH" % (num(d["txs"]), num(d["size"]), d["fees"])),
           row("difficulty", num(d["difficulty"])), row("ChainLock", d["lock"])]
    outs = sorted(d["outs"], key=lambda o: -o[1])
    if big:
        out.append(row("budget", "%s DASH, paid %s (%.1f%%), unused %s" % (num(d["budget"], 2), num(d["paid"], 2), d["used"], num(d["unused"], 2))))
    names = {}
    for r in snap["rows"]:
        if any(h == b[1] for h, _ in r["past"]):
            names.setdefault((r["addr"], round(r["amount"], 8)), []).append(r["name"])
    txs, payees, protx = st.txs.get(b[4]) or (None, set(), "")
    out += ["", paint("  PAYOUTS: THE COINBASE HAS %d OUTPUTS" % len(outs), "b")]
    for a, v, kind in outs:
        sat = int(round(v * 1e8))
        if kind:
            who = kind
        elif big and sat and sat % 1000000 == 0 and d["count"] >= 0:
            who = "proposal " + (" or ".join(names.get((a, round(v, 8)), [])) or "that is no longer listed")
        elif (a, sat) in payees:
            who = "masternode " + (protx if W >= 132 else protx[:12] + "…")
        else:
            who = "miner" if payees and a else ""
        out.append("  %16s  %-35s %s" % (num(v, 8), a or "-", who))
    out.append("")
    if txs is None:
        out.append(paint("  TRANSACTIONS", "b") + "  asking the node…" if not st.block_note.startswith("can't") else "  " + st.block_note)
    else:
        kinds = {}
        for x in txs:
            kinds[x[1]] = kinds.get(x[1], 0) + 1
        what = " · ".join("%d %s" % (n, k) for k, n in sorted(kinds.items(), key=lambda x: (-x[1], x[0])))
        out.append(paint("  %d TRANSACTIONS" % len(txs), "b") + "  " + what)
        chars = 64 if W >= 150 else 16 if W >= 100 else 8
        out.append(paint("  %4s  %s  %-19s  %7s  %4s  %4s  %16s  %10s  %s" % ("#", "txid".ljust(chars + (chars < 64)), "kind", "bytes", "in", "out", "DASH out", "fee", "InstantSend" if W >= 160 else "IS lock"), "b"))
        for i, (txid, kind, size, n_in, n_out, total, fee, locked) in enumerate(txs):
            out.append("  %4d  %s  %-19s  %7d  %4d  %4d  %16s  %10.8f  %s" % (i + 1, txid if chars == 64 else txid[:chars] + "…", kind, size, n_in, n_out, num(total, 8), fee,
                                                                            "yes" if locked else "-"))
    head, body = out[:1], out[1:]
    st.bpage, st.brows = max(1, room - 1), len(body)
    st.btop = max(0, min(st.btop, len(body) - st.bpage))
    below = len(body) - st.btop - st.bpage
    more = " · ".join(x for x in ("▲ %d lines" % st.btop if st.btop else "", "▼ %d lines" % below if below > 0 else "") if x)
    head[0] += "   " + paint(more, "cyan") if more else ""
    return (head + body[st.btop:st.btop + st.bpage] + [""] * room)[:room]


def list_box(st, snap, args, paint, W, name, n, base, full=False):
    """One of the LISTS: its title and n items from where it is scrolled; the title at screen row `base`."""
    items, key = list_items(st, name)
    heads = {"votes": 1, "blocks": 2, "superblocks": 2}.get(name, 0) if full else 0        # a summary of the blocks, the column titles
    n = max(1, n - heads)
    sel = st.vsel if name in SHEETS and vote_keys(st) else None
    source = st.sheet_items.get(name, st.recent)
    first = list_window(st, name, items, key, n, sel)
    shown = items[first:first + n]
    st.boxes[name] = (base, base + 1 + heads, n, len(items))
    on = full or st.focus == name
    if name == "changes":
        start = time.strftime("%m-%d %H:%M", time.gmtime(st.since + args.utc_offset * 3600)) if st.since else hm(st.start, args.utc_offset)
        about = ("newest first, since %s" % start, "since %s" % start)
    elif name in ("blocks", "superblocks"):
        about = ("time in the block; " + (st.block_note or "read from the node"),) * 2
    elif full:
        about = ("every current vote, RETURN = back from a PoSe ban, LOST = no longer counted; time signed in the vote", "time signed in the vote")
    else:
        about = ("time signed in the vote, +Nm = ahead of this clock; refreshes with the %d s scan" % args.tempo_every,
                 "time signed in the vote")
    up, down = ("newer", "older") if not heads or st.vsort == ("time", False) else ("above", "below")
    where = " · ".join(x for x in ("▲ %d %s" % (first, up) if first else "", "▼ %d %s" % (len(items) - first - len(shown), down)
                                   if len(items) > first + len(shown) else "") if x)
    if full:
        where = ("%d–%d of %d" % (first + 1, first + len(shown), len(items)) if shown else "none") + (" · " + where if where else "")
    one = not full and name == "votes" and st.vone and st.highlight
    head = ["LATEST VOTES on " + st.names.get(next((r["hash"] for r in snap["rows"] if r["hash"].startswith(st.highlight)), ""), "?")] * 2 if one else (("CHANGES SINCE THE LAST RUN", "CHANGES") if name == "changes" and st.since else LIST_TEXT[name])
    title = lambda long: (paint(("▶ " if on and not full else "") + head[0 if long else 1], *(("b", "cyan") if on else ("b",)))
                                + paint(" (%s)" % about[0 if long else 1], "dim" if on else "b") + ("  " + paint(where, "cyan") if where else ""))
    # a list that has the keys keeps its title short, the others say more (the stream shows it)
    out = [title(False) if on else fitting(W, title(True), title(False))]
    if heads:
        if st.typing or st.vfilter:
            text = paint("  FILTER ", "b", "cyan") + paint(st.vfilter, "b", "yellow") + (paint("▏", "b") if st.typing else "")
            count = "  " + paint("%s of %s %s" % (num(len(items)), num(len(source)), name), "cyan")
            tips = (["words: a part of a pool, miner, date, height or hash; or a column: %s" % x for x in
                     (("gap>10  pool-gap>60  txs>50  size>20  pool:viabtc  time<12-27",) if name == "blocks" else ("used<90  count>15  paid>7000  time>2025",))]
                    + [""]) if st.typing and name != "votes" else ["words: yes no abstain return evonode masternode, or part of a date, voter or proposal",
                    "yes no evonode masternode, or part of a voter or proposal", ""] if st.typing else [""]
            out = [fitting(W, *[text + count + ("  " + t if t else "") for t in tips], text)]
        if heads > 1:
            out.append(paint("  " + block_sums(name, items, W - 3), "dim" if not items else ""))
        st.vhead, line = base + heads, ""
        for col, at, _, big_first in sheet_cols(st):
            mark = ("▼" if big_first != st.vsort[1] else "▲") if col == st.vsort[0] else ""
            text, chosen = col + (" " + mark if mark else ""), col == st.vcol
            line += " " * (at - chosen - len(plain(line))) + (paint("[" + text + "]", "b", "cyan", "rev") if chosen else
                                                              paint(text, *(("b", "cyan") if mark else ("b",))))
        out.append(line)
    for i, it in enumerate(shown):
        line = list_line(st, snap, args, paint, name, it, full, W)
        if name in SHEETS:
            st.vote_rows[base + 1 + heads + i] = it[4]
            if sel is not None and it[4] == sel:
                line = vote_line(paint, "▶" + plain(line)[1:], it[2], "b", "cyan")
        out.append(line)
    if not shown:
        out.append(paint("  " + ("nothing seen yet" if name == "changes" else "no votes on it" if one and st.recent else "no %s matches the filter" % name[:-1] if source else
                                  st.block_note or "asking the node" if name != "votes" else "votes not scanned yet"), "dim"))
    return out


def who_page(st, snap, r, args, paint, W, room):
    """The voters of the selected proposal by voting address, a Pareto chart; or the active nodes that have not voted on it."""
    now, off = snap["now"], args.utc_offset
    mark = (EPIC["name"],) if paint.on and st.fx_256 else ("magenta", "b")
    who, need = voters(st, r, now), max(0, snap["thr"] - r["abs"])
    title = paint("▶ %s  %s" % (table_place(st, snap["rows"], r), r["name"]), *mark)
    title += "   " + paint("VOTES BY VOTING ADDRESS" if st.who == "votes" else "HAVE NOT VOTED ON IT YET", "b", "cyan")
    if who is None:
        return ([title, "", "  the votes and the node list are not read yet"] + [""] * room)[:room]
    size = 34 if W >= 100 else 12
    addr = lambda a: (a if len(a) <= size else a[:size - 1] + "…").ljust(size)
    nodes = lambda e, m: ", ".join("%d %s%s" % (n, k, "s" if n > 1 else "") for n, k in ((e, "evonode"), (m, "masternode")) if n)
    pct = lambda a, b: "%d%%" % round(100.0 * a / b) if b else "-"
    rows, about = [], []
    if st.who == "votes":
        top = max([r["yes"], r["no"], r["ab"], 1])
        head = "  %4s  %s  %-7s %6s  %5s  %5s  " % ("#", "voting address".ljust(size), "vote", "weight", "share", "sum")
        wide = W - 1 - len(head) - 27 if W >= 128 else W - 1 - len(head)
        head += "nodes".ljust(27) if W >= 128 else ""
        head += "Pareto: ▓ this address, ┃ all up to here"[:wide] if wide >= 12 else ""
        for outcome, style in (("yes", ("green",)), ("no", ("red",)), ("abstain", ())):
            groups, total, upto = who[outcome], sum(g[0] for g in who[outcome]), 0
            if not groups:
                about.append("  %-7s none" % outcome)
                continue
            text = "  %-7s weight %d from %d address%s · the largest %d (%s)" % (outcome, total, len(groups), "es" if len(groups) > 1 else "",
                                                                                groups[0][0], pct(groups[0][0], total))
            if outcome != "abstain":
                text += ", without it absY %d" % (r["abs"] + (groups[0][0] if outcome == "no" else -groups[0][0]))
            about.append(text + " · 80%% from %d" % enough(groups, 0.8 * total))
            for i, (w, a, e, m) in enumerate(groups):
                line = "  %4d  %s  %s %6d  %5s  %5s  " % (i + 1, addr(a), paint("%-7s" % outcome, *style), w, pct(w, total), pct(upto + w, total))
                line += nodes(e, m).ljust(27) if W >= 128 else ""
                if wide >= 12:
                    full = max(1, int(round(wide * total / float(top))))
                    x0, x1 = int(full * upto / float(total)), int(math.ceil(full * (upto + w) / float(total)))
                    line += paint("·" * x0, "dim") + paint("▓" * max(0, x1 - x0 - 1), *style) + paint("┃", "b", *style)
                rows.append(line)
                upto += w
    else:
        groups, upto = who["silent"], 0
        at = enough(groups, need) if need else None
        about = ["  weight %s on %s addresses: enabled nodes that voted on another proposal in the last %d days, but not on this one"
                 % (num(sum(g[0] for g in groups)), num(len(groups)), ACTIVE_DAYS),
                 "  %d short: yes votes of the first %s would be enough" % (need, "%d addresses" % at if at > 1 else "address") if at else
                 ("  %d short: more than all of them together" % need if need else "  it is %d above the threshold" % (r["abs"] - snap["thr"]))]
        head = "  %4s  %s  %6s  %6s  %-11s  %11s  %s" % ("#", "voting address".ljust(size), "weight", "sum", "last vote", "yes/no cast", "nodes")
        for i, (w, a, e, m, last, yes, no) in enumerate(groups):
            upto += w
            line = "  %4d  %s  %6d  %6d  %-11s  %5d/%-5d  %s" % (i + 1, addr(a), w, upto, time.strftime("%m-%d %H:%M", time.gmtime(last + off * 3600)),
                                                                yes, no, nodes(e, m))
            rows.append(paint(line, "yellow") if at and i < at else line)
    st.wpage, st.wrows = max(1, room - len(about) - 4), len(rows)
    st.wtop = max(0, min(st.wtop, len(rows) - st.wpage))
    shown = rows[st.wtop:st.wtop + st.wpage]
    below = len(rows) - st.wtop - len(shown)
    where = " · ".join(x for x in ("%d–%d of %d" % (st.wtop + 1, st.wtop + len(shown), len(rows)) if shown else "", "▼ %d more" % below if below else "") if x)
    return ([title + "   " + paint(where, "cyan")] + about + ["", paint(head, "b")] + shown + [""] * room)[:room]


def vote_details(st, snap, args, paint, W, room):
    """The selected line of the latest votes list in full, in place of the table: exactly `room` lines.

    A vote: when it was signed and seen, the proposal it is on, the node that cast it and all of that node's current
    votes. A RETURN line: the node and its votes. A LOST line: the vote and why it no longer counts.
    """
    now, off = snap["now"], args.utc_offset
    zone = "UTC%+g" % off if off else "UTC"
    when = lambda t: time.strftime("%Y-%m-%d %H:%M:%S ", time.gmtime(t + off * 3600)) + zone
    stamp = lambda t: time.strftime("%m-%d %H:%M", time.gmtime(t + off * 3600))
    votes = votes_shown(st)
    pos = next((i for i, v in enumerate(votes) if v[4] == st.vsel), None)
    item = votes[pos] if pos is not None else st.vitem
    if item is None:
        st.vdetail = False
        return [paint("  no vote selected", "dim")] + [""] * (room - 1)
    st.vitem = item
    t, hh, outc, w, vk, voter = item[:6]
    ret, lost = outc == "RETURN", outc == "LOST"
    kind = "evonode" if w >= 4 else "masternode"
    colour = lambda o: ("green",) if o in ("yes", "RETURN") else ("red",) if o == "no" else ("yellow",) if o == "LOST" else ("dim",)
    key = lambda k, v: paint("  %-12s" % k, "dim") + v

    where = ("%d of %d" % (pos + 1, len(votes))) if pos is not None else "no longer current"
    what = "back from a PoSe ban" if ret else ("was %s " % item[6] if lost else "") + "on " + st.names.get(hh, hh[:8])
    title = "▶ %s  " % where + paint("%s x%d %s" % (outc.upper(), w, kind), "b", *colour(outc)) + "  " + paint(what, "b")
    body = [title]
    if pos is None:
        body.append(paint("  this vote is no longer in the node's list: the node voted again, left the list or changed its voting key", "yellow"))

    body += ["", paint("RETURN" if ret else "VOTE", "b")]
    if ret:
        body.append(key("seen", "%s, %s ago (the node's status went back to ENABLED)" % (when(t), ago(now - t))))
    else:
        if lost:
            body.append(key("lost", "%s, %s ago (when this was seen)" % (when(t), ago(now - t))))
            body.append(key("why", paint({"left": "the node left the list: its collateral was spent, so Dash Core dropped its votes",
                                          "key": "the node changed its voting key, so Dash Core dropped the votes signed with the old one",
                                          "node": "not known: the node is on the list and its voting key is the same"}[item[7]], "yellow")))
            t, outc, vk = item[8], item[6], vk[5:] + "…"
        ahead = int(t - now) // 60
        body.append(key("signed", "%s, %s" % (when(t), "%d min ahead of this clock" % ahead if ahead >= 1 else ago(now - t) + " ago")))
        seen = st.seen.get(vk, 0.0)
        if not lost:
            body.append(key("seen here", when(seen) if seen else "already there when the votes were first scanned"))
        body.append(key("outcome", paint(outc, *colour(outc)) + ", weight %d (%s vote), signal funding" % (w, kind)))
        body.append(key("vote hash", vk))
        r = next((x for x in snap["rows"] if x["hash"] == hh), None)
        body += ["", paint("PROPOSAL", "b")]
        if r is None:
            body.append(key("hash", hh + paint("  no longer in the node's list", "yellow")))
        else:
            good = r["status"] in ("FUND", "IN-TRIG")
            body.append(key("name", r["name"]))
            body.append(key("absY", "%d of %d  " % (r["abs"], snap["thr"]) + paint(r["status"], "green" if good else "yellow", "b")
                            + ("  " + STATUS_TEXT[r["status"]] if r["status"] in STATUS_TEXT else "")))
            body.append(key("votes", "yes %d · no %d · abstain %d (weighted)" % (r["yes"], r["no"], r["ab"])))
            body.append(key("asks", "%s DASH%s" % (num(r["amount"], 2), " × %d payments" % r["npay"] if r.get("npay", 1) > 1 else "")))
            body.append(key("hash", r["hash"]))

    info = st.node_info.get(voter, {})
    status = (st.mn_status or {}).get(voter)
    body += ["", paint("NODE", "b")]
    body.append(key("collateral", voter))
    if info.get("proTxHash"):
        body.append(key("proTxHash", info["proTxHash"]))
    state = paint(status, "green" if status == "ENABLED" else "red", "b") if status else paint("not on the list", "yellow", "b")
    pose = info.get("pospenaltyscore", "")
    body.append(key("status", "%s %s%s" % (kind, state, ", PoSe penalty %s" % pose if pose not in ("", "0") else "")))
    paid_t = int(info.get("lastpaidtime") or 0) if info.get("lastpaidtime", "").isdigit() else 0
    if paid_t:
        body.append(key("last paid", "block %s, %s (%s ago)" % (num(int(info.get("lastpaidblock") or 0)), stamp(paid_t), ago(now - paid_t))))
    if info.get("payee"):
        body.append(key("payee", info["payee"]))
    if info.get("votingaddress"):
        body.append(key("voting key", info["votingaddress"]))

    mine = sorted(((v[0], ph, v[1], v[4]) for ph, vs in st.votes.items() for v in vs if v[3] == voter), reverse=True)
    count = lambda o: sum(1 for m in mine if m[2] == o)
    body += ["", paint("ITS CURRENT VOTES", "b") + paint("  %d: yes %d · no %d · abstain %d (newest first, %s)"
                                                         % (len(mine), count("yes"), count("no"), count("abstain"), zone), "dim")]
    if not mine:
        body.append(paint("  none" if st.votes else "  votes not scanned yet", "dim"))
    cell_w = 62
    per_line = max(1, (W - 1) // cell_w)
    left = max(0, room - len(body))
    pick = mine[:left * per_line]
    tall = -(-len(pick) // per_line) if pick else 0
    cells = []
    for vt, ph, o, k in pick:
        cell = "%s %s  %s %s" % ("▶" if k == vk else " ", stamp(vt), paint("%-7s" % o, *colour(o)), trunc(st.names.get(ph, ph[:8]), cell_w - 26))
        cells.append(vote_line(paint, cell, o, "b", "cyan") if k == vk else cell)
    body += side_by_side(cells, tall, cell_w)
    return (body + [""] * room)[:room]


def panel(st, snap, args, paint, W, lw, ls, bt, off):
    """Big-digit milestones and a superblock-cycle progress bar (4 lines)."""
    now = snap["now"]
    eta = time.strftime("%H:%M", time.gmtime(now + ls * bt + off * 3600))
    groups = [("blocks to SB", str(max(0, ls)), ("b",)), ("SB ETA" + (" UTC%+g" % off if off else " UTC"), eta, ("b",))]
    hlr = [r for r in snap["rows"] if st.highlight and r["hash"].startswith(st.highlight)]
    if hlr:
        r = hlr[0]
        ok = r["abs"] >= snap["thr"]
        groups.append(("absY / %d  %s" % (snap["thr"], trunc(r["name"], 18)), "%d/%d" % (r["abs"], snap["thr"]),
                       ("green", "b") if ok else ("red", "b")))
    if st.anim is not None:
        f = int(st.anim * ANIM_FRAMES)
        groups[0] = (groups[0][0], groups[0][1], ("yellow", "b") if f % 2 == 0 else ("cyan", "b"))
    cols = [big(txt) for _, txt, _ in groups]
    widths = [max(len(c[0]), len(g[0])) + 3 for c, g in zip(cols, groups)]
    lines = ["".join(paint(g[0].ljust(wd), "dim") for g, wd in zip(groups, widths))]
    for i in range(3):
        lines.append("".join(paint(c[i].ljust(wd), *g[2]) for c, g, wd in zip(cols, groups, widths)))
    if lw > 0:
        state = paint("trigger window opens in %s blocks" % num(lw), "yellow", "b")
    else:
        state = paint("TRIGGER WINDOW OPEN", "magenta", "b")
    cyc = snap["cycle"]
    start = snap["sb"] - cyc
    bw = max(10, min(60, W - 60))
    pos = min(bw, max(0, int((snap["h"] - start) * bw / float(cyc))))
    wpos = min(bw - 1, max(0, int((snap["win"] - start) * bw / float(cyc))))
    cells = ["▓" if k < pos else "░" for k in range(bw)]
    cells[wpos] = "┃"
    if st.anim is not None and pos > 0:
        q = min(pos - 1, int(ease(st.anim) * pos))
        for k in range(max(0, q - 3), q + 1):
            cells[k] = "█" if k == q else "▒"
    lines.append("SB cycle ▕%s▏ %3d%%   %s" % (paint("".join(cells), "cyan"), 100 * (snap["h"] - start) // cyc, state))
    return lines


def zmq_status(st):
    subs = st.zmq
    if not subs:
        return "polling"
    topics = sorted({t.replace("hash", "").replace("raw", "").replace("governance", "")
                     for z in subs if z.state == "live" for t in z.topics})
    if not topics:
        return "zmq %s, polling" % subs[0].state
    return "zmq live: %s" % "+".join(topics)


def write_csv(path, snap):
    new = not os.path.exists(path)
    with open(path, "a") as f:
        if new:
            f.write("utc,height,hash,name,amount,abs_yes,yes,no,abstain,status\n")
        ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(snap["now"]))
        for r in snap["rows"]:
            f.write('%s,%d,%s,"%s",%.2f,%d,%d,%d,%d,%s\n' % (ts, snap["h"], r["hash"], r["name"].replace('"', "'"),
                                                              r["amount"], r["abs"], r["yes"], r["no"], r["ab"], r["status"]))


def find_home(st, rows, want):
    """--highlight: take the one proposal whose hash starts with it; otherwise a note in the footer says why there is none."""
    if not want or st.home:
        return
    hits = [r["hash"] for r in rows if r["hash"].startswith(want)]
    if len(hits) != 1:
        st.note = "--highlight %s: %s" % (want, "%d proposals start with it, give more digits" % len(hits) if hits else "no such proposal")
        return
    st.home, st.note = hits[0], ""
    if not st.nav:
        st.highlight = st.home


def main():
    args = parse_args()
    if hasattr(sys.stdout, "reconfigure"):      # the view needs UTF-8, whatever the locale says
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    # The main thread draws, the node thread asks the node, so a slow node never holds up the keys. `lock` guards the
    # state: the main thread holds it except while it waits, the node thread except while the node works.
    lock = threading.Lock()
    lock.acquire()
    rpc = Rpc(args.cli, lock)
    tty = sys.stdout.isatty() and not args.once and not args.frames
    paint = Paint((sys.stdout.isatty() or args.color) and not args.no_color)
    st = State()
    st.start = time.time()
    st.fx_256 = sys.stdout.isatty() and not args.frames
    st.ascii_tags = args.frames
    st.keys = tty and sys.stdin.isatty()
    st.bare = args.hide_keys
    wake, keyed, resized, cue = (threading.Event() for _ in range(4))
    cues, votes_due, added, told = set(), [False], [0], []
    try:
        open_history(st, args)
    except OSError as e:
        sys.exit("can't read the history file: " + one_line(e))

    def refresh():
        """Ask the node once: (snapshot or None, error text)."""
        todo = set(cues)        # what comes in from here on is for the next time
        cues.clear()
        cue.clear()
        try:
            snap = poll(rpc, st)
            find_home(st, snap["rows"], args.highlight)
            votes_due[0] |= "votes" in todo or snap["now"] in st.pulse.values()
            since_scan = time.time() - st.tempo_at
            if since_scan >= args.tempo_every or (votes_due[0] and since_scan >= 5):
                votes_due[0] = False
                scan_tempo(rpc, st, snap["rows"])
                try:
                    added[0] = keep_history(rpc, st, snap)
                except OSError as e:
                    return snap, "can't write the history file: " + one_line(e)
        except (RuntimeError, OSError) as e:
            return None, "RPC error: " + one_line(e)[:200]
        except Exception as e:      # an answer that this script doesn't understand: keep the screen alive
            return None, "can't read the node's answer: %s %s" % (type(e).__name__, one_line(e)[:160])
        if tty and snap["now"] <= st.tempo_at:           # the votes were scanned too
            try:
                if not told:
                    told.append(True)
                    since_last_run(st, snap, args.utc_offset)
                keep_last_run(st, snap)
            except OSError as e:
                return snap, "can't write the history file: " + one_line(e)
        if args.csv:
            try:
                write_csv(args.csv, snap)
            except OSError as e:
                return snap, "can't write the CSV file: " + one_line(e)
        return snap, ""

    if args.record:
        snap, err = refresh()
        if snap is None or err:
            sys.exit(err)
        print("%d new votes, %d in all: %s" % (added[0], len(st.old_votes), st.hist_path))
        return

    if args.once:
        snap, err = refresh()
        if snap is None:
            sys.exit(err)
        sys.stdout.write("\n".join(render(st, snap, args, paint, err)) + "\n")
        return

    saved = None
    if st.keys:
        import termios
        import tty as ttymode
        fd = sys.stdin.fileno()
        saved = termios.tcgetattr(fd)

    def screen(on):
        """Take the terminal over, or give it back as it was. Straight to the descriptor: a signal can land inside a write."""
        if not tty:
            return
        mouse = st.mouse = st.keys and not args.no_mouse
        try:
            if on:
                if saved:
                    ttymode.setcbreak(fd)
                # the alternate screen without a cursor; report clicks and the wheel in the SGR form
                os.write(sys.stdout.fileno(), b"\033[?1049h\033[?25l" + (b"\033[?1000h\033[?1006h" if mouse else b""))
            else:
                os.write(sys.stdout.fileno(), (b"\033[?1006l\033[?1000l" if mouse else b"") + b"\033[?2026l\033[0m\033[?25h\033[?1049l")
                if saved:
                    termios.tcsetattr(fd, termios.TCSADRAIN, saved)
        except (OSError, termios.error if saved else OSError):      # the terminal is gone
            pass

    def leave(*_):
        screen(False)
        os._exit(0)         # a normal exit would wait for threads that are blocked in a read

    def crash():
        """An error in this script: the terminal first, then the message."""
        screen(False)
        traceback.print_exc()
        sys.stderr.flush()
        os._exit(1)

    def suspend(*_):        # Ctrl-Z: the shell gets a clean terminal, and "fg" brings the view back
        screen(False)
        signal.signal(signal.SIGTSTP, signal.SIG_DFL)
        os.kill(os.getpid(), signal.SIGTSTP)
        signal.signal(signal.SIGTSTP, suspend)
        screen(True)
        on_resize()

    def on_resize(*_):
        resized.set()
        wake.set()

    signal.signal(signal.SIGINT, leave)
    signal.signal(signal.SIGTERM, leave)
    if tty:     # --frames keeps a fixed size, and under nohup it keeps ignoring SIGHUP
        for name, act in (("SIGHUP", leave), ("SIGQUIT", leave), ("SIGTSTP", suspend), ("SIGWINCH", on_resize)):
            if hasattr(signal, name):
                signal.signal(getattr(signal, name), act)
    if args.frames:  # a feed over ssh ends with its reader: stdin closes when the ssh client goes away
        def watch_stdin():
            while sys.stdin.buffer.read(4096):
                pass
            os._exit(0)

        threading.Thread(target=watch_stdin, daemon=True).start()
    screen(True)

    def show(frame):
        if tty:
            sys.stdout.write(SYNC[0] + "\033[H" + "\n".join(l + "\033[K" for l in frame) + "\033[J" + SYNC[1])
        else:
            sys.stdout.write("\n".join(frame) + "\n")
        if args.frames:
            sys.stdout.write("\f")
        sys.stdout.flush()

    shown = {"frame": None, "view": False}

    def draw(snap, err):
        """Render and show; between the list and the details the old screen falls apart first."""
        slow = time.time() - rpc.since if rpc.since else 0
        if slow > SLOW_S:
            err = "the node has not answered for %d s, the numbers are from %s" % (slow, hms(snap["now"], args.utc_offset))
        frame, view = render(st, snap, args, paint, err), st.view
        if tty and shown["frame"] and view != shown["view"] and st.anim is None and not args.no_anim:
            fall(shown["frame"], frame)
        show(frame)
        shown.update(frame=frame, view=view)

    def fall(old, new):
        """One view falls to a heap; when its last letter is down, the heap drops out and the next view drops in."""
        # a wide character can't fall as two halves: two blots until it is back on its place
        old, new = [[(c if c[0] and not wide(c[0]) else ("▒", c[1])) for c in cells_of(l)] for l in old], \
                   [[(c if c[0] and not wide(c[0]) else ("▒", c[1])) for c in cells_of(l)] for l in new]
        H, W = max(len(old), len(new)), max(len(l) for l in old + new)
        blank = (" ", "")

        def picture(n, layers):
            grid = [[blank] * W for _ in range(H)]
            for cols, how in layers:
                fall_fx(grid, cols, n, how)
            return grid

        pile = ((plan_fall(old, random, PILE_T), "pile"),)
        seen, heap = picture(0, pile), picture(9999, pile)
        swap = ((plan_fall(heap, random, OUT_T), "out"), (plan_fall(new, random, IN_T), "in"))
        for layers, rest in (pile, heap), (swap, picture(9999, swap)):
            t0, n = time.monotonic(), 0
            while seen != rest:
                n = max(n + 1, int((time.monotonic() - t0) * FALL_FPS))     # late: go on from where the letters are by now
                grid = picture(n, layers)
                step = "".join("\033[%d;1H%s\033[K" % (r + 1, line_of(grid[r])) for r in range(H) if grid[r] != seen[r])
                if keyed.wait(max(0.0, t0 + n / float(FALL_FPS) - time.monotonic())) or resized.is_set():
                    return      # a key or a resize: straight to the new view
                sys.stdout.write(SYNC[0] + step + SYNC[1])
                sys.stdout.flush()
                seen = grid

    def read_keys():
        """Arrow keys and clicks move the selection, Enter opens it, f fires a show, q quits."""
        buf = b""
        while True:
            more = select.select([fd], [], [], 0.1)[0] if buf else True    # a lone ESC: wait for the rest of a sequence
            if more:
                data = os.read(fd, 256)
                if not data:
                    return
                buf += data
            names, buf = split_keys(buf, final=not more)
            hit = False
            for k in names:
                if k[0] == "char":
                    if st.typing:
                        hit = type_filter(st, k[1]) or hit
                        continue
                    k = KEY_CHR.get(k[1])
                if k is None:
                    continue
                if k == "quit":
                    os.kill(os.getpid(), signal.SIGTERM)    # the main thread does it, between two writes
                    wake.set()                              # it may have fallen asleep just before the signal came
                elif k == "esc" and st.anim is not None:
                    st.skip = True
                elif k == "fire":
                    if not args.no_anim:
                        st.fx_queue.append([("show", 0)])
                        hit = True
                elif st.last is not None:
                    hit = handle_key(st, st.last["rows"], k, time.time()) or hit
            if hit:
                keyed.set()
                wake.set()

    def keys():
        try:
            read_keys()
        except OSError:         # the terminal is gone
            pass
        except Exception:
            crash()

    if st.keys:
        threading.Thread(target=keys, daemon=True).start()

    def play(kinds, snap, err):
        frames = max(FX_FRAMES[k[0]] for k in kinds)
        st.fx_kinds, st.fx_plan, st.fx_label, st.skip = kinds, None, fx_label(kinds, st, snap), False
        due = time.monotonic()
        for k in range(frames):
            if st.skip:
                break
            st.anim = k / float(frames)
            draw(snap, err)
            due = max(due + ANIM_STEP, time.monotonic())        # an even pace, whatever a frame costs to draw
            time.sleep(due - time.monotonic() if due > time.monotonic() else 0)
        st.anim = st.fx_kinds = st.fx_plan = st.fx_label = None

    def on_topic(topic):        # a ZMQ message: a new block, vote or object
        cues.add("votes" if "governance" in topic else "block")
        cue.set()

    news = []       # answers of the node thread that aren't on the screen yet

    def ask_node():
        lock.acquire()
        st.zmq = start_zmq(args, rpc, on_topic)
        while True:
            t0 = time.time()
            news.append(refresh())
            wake.set()
            lock.release()
            due = t0 + args.interval
            if votes_due[0]:            # too early for another scan: come back for it
                due = min(due, st.tempo_at + 5)
            if cue.wait(max(1.0, due - time.time())):
                time.sleep(1.5)                                     # let a burst of notifications arrive
                time.sleep(max(0.0, t0 + 3 - time.time()))          # at most one refresh per 3 s
            lock.acquire()

    def run():
        snap, err, demo = None, "", args.demo_fx
        while True:
            lock.release()
            wake.wait(None if not rpc.since else 5 if time.time() - rpc.since > SLOW_S else SLOW_S + 1)
            lock.acquire()
            wake.clear()
            keyed.clear()
            if resized.is_set():
                time.sleep(0.05)        # let a drag settle; later resizes set the flag again
                resized.clear()
                sys.stdout.write("\033[2J")
            fresh = bool(news)
            while news:
                got, err = news.pop(0)
                snap = got or snap
            if st.ring:
                st.ring = False
                if tty and not args.no_bell:
                    sys.stdout.write("\a")
            if snap is None:
                if err or tty:
                    show(["waiting for dash-cli: " + err.replace("RPC error: ", "", 1) if err else "asking the node…"])
                continue
            if args.demo_alert and fresh and not err:
                args.demo_alert = False
                st.alerts.append((snap["now"], "TEST: this is how an alert looks and sounds", "yellow"))
                sys.stdout.write("" if args.no_bell or not tty else "\a")
            if demo and fresh and not err:
                if args.demo_miner:     # demo only: show this miner tag for the newest block and the last superblock
                    st.miners[snap["h"]] = st.miners[snap["sb"] - snap["cycle"]] = args.demo_miner
                    st.blk_miner = (snap["h"], args.demo_miner)
                    st.sb_miner = (snap["sb"] - snap["cycle"], args.demo_miner)
                if tty:
                    draw(snap, err)     # finding the last c2pool block can take some seconds
                st.fx_queue[:0] = demo_queue(demo, st, snap, rpc, args.demo_novote, args.demo_cross)
                demo = None
            queue, st.fx_queue = st.fx_queue, []
            if queue and (tty or args.frames) and not args.no_anim:
                if not st.rowpos:
                    render(st, snap, args, paint, err)  # lay the rows out once so fountains know where to start
                for kinds in queue:
                    play(kinds, snap, err)
            draw(snap, err)

    def read_blocks():
        """Fill the block lists while they are open; a dash-cli of its own keeps the votes and the keys free."""
        ask, done = Rpc(args.cli), {}

        def told():
            if st.expand in ("blocks", "superblocks"):
                with lock:
                    if st.vsel is None:
                        move_vote(st, None)
                keyed.set()
                wake.set()
        while True:
            time.sleep(0.3)
            name, last = st.expand, st.last
            if name not in ("blocks", "superblocks") or not last:
                continue
            tip = last["h"] if name == "blocks" else last["sb"] - last["cycle"]
            unlocked = name == "blocks" and any(b[5]["lock"] == "no" for b in st.sheet_items[name][:3])
            if done.get(name, (0, 0))[0] == tip and not (unlocked and time.time() - done[name][1] > 10):
                continue
            try:
                if read_sheet(ask, st, name, tip, args.blocks if name == "blocks" else SUPERBLOCKS, last["cycle"], told, lambda: st.expand == name):
                    done[name] = (tip, time.time())
            except (RuntimeError, OSError, KeyError, IndexError, TypeError, ValueError) as e:
                st.block_note = "can't read the blocks: " + one_line(e)[:80]
                told()
                time.sleep(10)

    def read_opened():
        """Read the transactions of the block that is open, apart from the lists: those can take a while."""
        ask, failed = Rpc(args.cli), (None, 0.0)
        while True:
            time.sleep(0.2)
            key = st.vsel if st.vdetail and st.expand in ("blocks", "superblocks") else None
            if not key or key in st.txs or (failed[0] == key and time.time() - failed[1] < 10):
                continue
            try:
                found = read_txs(ask, key)
            except (RuntimeError, OSError, KeyError, IndexError, TypeError, ValueError):
                failed = (key, time.time())
                continue
            with lock:
                while len(st.txs) >= 50:
                    del st.txs[next(iter(st.txs))]
                st.txs[key] = found
            keyed.set()
            wake.set()

    if st.keys:
        threading.Thread(target=read_blocks, daemon=True).start()
        threading.Thread(target=read_opened, daemon=True).start()
    threading.Thread(target=ask_node, daemon=True).start()
    wake.set()
    try:
        run()
    except BrokenPipeError:     # the reader has gone
        os._exit(0)
    except Exception:
        crash()


if __name__ == "__main__":
    main()
