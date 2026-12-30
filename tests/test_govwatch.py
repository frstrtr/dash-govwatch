"""Tests of govwatch.py against a made-up node. Run from the repository: python3 -m unittest discover -s tests

Expected numbers are worked out by hand from the made-up votes (see example() in fakenode.py), never copied from the program.
"""
import contextlib
import fcntl
import io
import json
import os
import pty
import re
import select
import struct
import subprocess
import sys
import tempfile
import termios
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]
import fakenode  # noqa: E402
import govwatch as g  # noqa: E402

PROGRAM = os.path.join(os.path.dirname(HERE), "govwatch.py")
SIZES = ((240, 60), (200, 60), (157, 54), (120, 40), (100, 40), (80, 24), (60, 24), (40, 12))
# every command that govwatch may send; none of them changes anything on a node
READ_ONLY = {"getblockcount", "getblockhash", "getblockheader", "getblock", "getrawtransaction", "getblockstats", "getsuperblockbudget", "getgovernanceinfo",
             "getzmqnotifications", "gobject count", "gobject list", "gobject getcurrentvotes", "masternode count", "masternode list", "masternode payments"}


def command(call):
    return " ".join(call[:2]) if call[0] in ("gobject", "masternode") else call[0]


class View:
    """govwatch without a terminal: feed() takes what a terminal sends, screen() gives the lines without colours."""

    def __init__(self, node, *options):
        with mock.patch.object(sys, "argv", ["govwatch", "--zmq", "off", "--history", "off"] + list(options)):
            self.args = g.parse_args()
        self.node, self.clock = node, 1000.0
        self.st = g.State()
        self.st.start, self.st.keys, self.st.mouse = time.time(), True, True
        self.size(157, 54)
        g.open_history(self.st, self.args)
        self.poll()
        g.find_home(self.st, self.snap["rows"], self.args.highlight)
        self.scan()

    def size(self, columns, lines):
        self.columns, self.lines = columns, lines

    def poll(self):
        self.snap = g.poll(self.node, self.st)
        return self.snap

    def scan(self):
        g.scan_tempo(self.node, self.st, self.snap["rows"])

    def keep(self):
        """A refresh with a scan, as the program does it."""
        self.poll()
        self.scan()
        return g.keep_history(self.node, self.st, self.snap)

    def start(self):
        """The first refresh of a session in a terminal."""
        self.keep()
        g.since_last_run(self.st, self.snap, 0)
        g.keep_last_run(self.st, self.snap)
        return self

    def changes(self):
        return [e[1] for e in self.st.events]

    def lost(self):
        """{(proposal, outcome, why)} of the LOST lines."""
        return sorted((self.st.names[v[1]].replace("example-", ""), v[6], v[7]) for v in self.st.recent if v[2] == "LOST")

    def raw(self):
        with mock.patch.dict(os.environ, COLUMNS=str(self.columns), LINES=str(self.lines)):
            return g.render(self.st, self.snap, self.args, g.Paint(True))

    def screen(self):
        lines = [g.plain(x) for x in self.raw()]
        assert len(lines) <= self.lines, "%d lines on a screen of %d" % (len(lines), self.lines)
        for x in lines:
            assert g.width(x) < self.columns, "too wide for %d: %r" % (self.columns, x)
        return lines

    def feed(self, data):
        keys, rest = g.split_keys(data, True)
        assert not rest, rest
        for k in keys:
            self.clock += 1
            if k[0] == "char":
                if self.st.typing:
                    g.type_filter(self.st, k[1])
                    self.screen()
                    continue
                k = g.KEY_CHR.get(k[1])
            if k:
                g.handle_key(self.st, self.snap["rows"], k, self.clock)
                self.screen()
        return self

    def row(self, name):
        return next(r for r in self.snap["rows"] if r["name"] == name)

    def table(self):
        """The names in the order of the table."""
        return [r["name"].replace("example-", "") for r in g.table_rows(self.st, self.snap["rows"])]

    def votes(self):
        return g.votes_shown(self.st)


class Case(unittest.TestCase):
    def setUp(self):
        self.node, self.ids = fakenode.example(time.time())

    def view(self, *options):
        return View(self.node, *options)

    def assertOnScreen(self, view, text):
        self.assertIn(text, "\n".join(view.screen()))


class Rules(Case):
    def test_threshold_exactly_below_and_above(self):
        v = self.view()
        self.assertEqual(v.snap["thr"], 40)                     # (200 + 50 * 4) / 10
        self.assertEqual((v.row("example-bridge")["abs"], v.row("example-bridge")["status"]), (40, "FUND"))        # 44 - 4, exactly at it
        self.assertEqual((v.row("example-lamp")["abs"], v.row("example-lamp")["status"]), (39, "short 1"))
        self.node.vote(self.ids["lamp"], "yes", [39, 40])       # 41, one above; 60 + 40 are taken: no room for its 5 DASH
        self.node.budget = 105.0
        v.poll()
        self.assertEqual((v.row("example-lamp")["abs"], v.row("example-lamp")["status"]), (41, "FUND"))

    def test_an_evonode_counts_four(self):
        v = self.view()
        self.assertEqual(v.row("example-bridge")["yes"], 44)    # 11 evonodes
        self.node.vote(self.ids["bridge"], "no", [200])         # one changes its mind: 40 yes, 8 no
        v.poll()
        r = v.row("example-bridge")
        self.assertEqual((r["yes"], r["no"], r["abs"]), (40, 8, 32))
        self.assertTrue(any(text.startswith("-4Y +4N") and "absY 32" in text for _, text, _ in v.st.events), list(v.st.events))
        v.scan()                                                # that vote and the four older ones of the last hour
        self.assertEqual(v.st.tempo[self.ids["bridge"]][:4], (0, 4, 0, 4))
        self.node.vote(self.ids["bridge"], "no", [201], ago=60)
        v.scan()
        self.assertEqual(v.st.tempo[self.ids["bridge"]][:4], (0, 8, 0, 8))

    def test_a_banned_node_moves_the_threshold_not_the_votes(self):
        v = self.view()
        self.node.status[205] = "POSE_BANNED"                   # 396 / 10 = 39; it voted for the bridge
        v.poll()
        self.assertEqual(v.snap["thr"], 39)
        self.assertEqual(v.row("example-bridge")["abs"], 40)
        self.assertNotIn("short", v.row("example-lamp")["status"])
        self.assertTrue(any("threshold 40 → 39" in e[1] for e in v.st.events))
        self.assertTrue(any("PoSe-BANNED" in e[1] and "enabled now 49 evonodes, 200 masternodes" in e[1] for e in v.st.events), list(v.st.events))
        self.node.status[205] = "ENABLED"
        v.poll()
        self.assertEqual(v.snap["thr"], 40)
        self.assertTrue(any("RETURNED from a PoSe ban" in e[1] for e in v.st.events))
        self.assertEqual(len(v.st.returns), 1)

    def test_equal_votes_the_greater_hash_first(self):
        names = self.view().table()
        self.assertEqual(names, ["garden", "library", "bridge", "lamp", "twin-b", "twin-a", "past", "future"])      # bb… before aa…

    def test_a_proposal_that_does_not_fit_is_passed_over(self):
        v = self.view()
        self.assertEqual(v.row("example-library")["status"], "nobudget")                                             # 60 + 50 > 100
        self.assertEqual(v.row("example-bridge")["status"], "FUND")                                                  # 60 + 40 = 100
        self.assertEqual(v.snap["alloc"], 100.0)
        self.node.budget = 99.99
        v.poll()
        self.assertEqual(v.row("example-bridge")["status"], "nobudget")
        self.assertEqual(v.snap["alloc"], 60.0)

    def test_payment_window_has_two_hours_of_slack(self):
        at = time.time() + 500 * g.TARGET_SPACING               # the next superblock as Dash Core estimates it
        for name, start, end, status in (("early", 7100, 90000, "short 40"), ("too-early", 7300, 90000, "later"),
                                         ("late", -90000, -7100, "short 40"), ("too-late", -90000, -7300, "ended")):
            h = self.node.propose(name, 1)
            data = json.loads(self.node.proposals[h]["DataString"])
            data.update(start_epoch=int(at + start), end_epoch=int(at + end))
            self.node.proposals[h]["DataString"] = json.dumps(data)
            with self.subTest(name):
                self.assertEqual(self.view().row(name)["status"], status)

    def test_paid_and_missed_payments(self):
        v = self.view()
        v.feed(b"/past\r\r")
        text = "\n".join(v.screen())
        self.assertIn("1 paid, 10.00 DASH", text)
        self.assertIn("1 missed, 10.00 DASH", text)
        self.assertRegex(text, r"#1 \S+ paid")
        self.assertRegex(text, r"#2 \S+ missed")

    def test_the_leading_trigger_decides(self):
        v = self.view()
        names = [self.ids["garden"], self.ids["library"]]
        self.node.triggers = {"cc" * 32: {"AbsoluteYesCount": 30, "YesCount": 30, "NoCount": 0, "DataString": json.dumps(
            {"event_block_height": 21000, "proposal_hashes": "|".join(names), "payment_addresses": "a|b", "payment_amounts": "60|50"})}}
        v.poll()
        self.assertEqual([v.row("example-" + n)["status"] for n in ("garden", "library", "bridge", "lamp")], ["IN-TRIG", "IN-TRIG", "not-in-T", "short 1"])

    def test_a_new_superblock_starts_the_tracking_anew(self):
        v = self.view()
        self.node.tip = 21000
        v.poll()
        self.assertEqual(v.snap["sb"], 22000)
        self.assertTrue(any("SUPERBLOCK 21,000 mined" in e[1] for e in v.st.events))
        self.assertTrue(all(r["drun"] == 0 for r in v.snap["rows"]))


class LostVotes(Case):
    """Node 100 votes no on library and bridge, node 10 yes on garden, library, lamp and the twins and abstain on past."""

    NODE_10 = [("garden", "yes"), ("lamp", "yes"), ("library", "yes"), ("past", "abstain"), ("twin-a", "yes"), ("twin-b", "yes")]

    def setUp(self):
        super().setUp()
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path = os.path.join(d.name, "votes.jsonl")

    def session(self, *options):
        return self.view("--history", self.path, *options)

    def written(self, kind):
        with open(self.path) as f:
            return [d for d in map(json.loads, f) if d[0] == kind]

    def test_a_node_leaves_the_list(self):
        v = self.session("--highlight", self.ids["bridge"][:8])
        self.assertEqual(v.keep(), 231)
        self.assertEqual(v.lost(), [])
        self.node.leave(100)
        self.assertEqual(v.keep(), 0)
        self.assertEqual((v.row("example-library")["abs"], v.row("example-bridge")["abs"], v.snap["thr"]), (51, 41, 39))
        self.assertEqual(v.lost(), [("bridge", "no", "left"), ("library", "no", "left")])
        who = "masternode %s…-0" % fakenode.digest("node 100")[:8]
        self.assertIn("VOTES LOST: %s left the list  (no on example-bridge; in all 2 votes: no 2)" % who, v.changes())
        self.assertEqual([(d[2], len(d[4])) for d in self.written("lost")], [("left", 2)])
        v.keep()
        self.assertEqual(sum("VOTES LOST" in x for x in v.changes()), 1)            # told once
        self.assertEqual(len(self.written("lost")), 1)
        self.assertOnScreen(v, "was no, node left the list")
        v.feed(b"\r")
        self.assertOnScreen(v, "lost and not cast again: no 1 (nodes: 1 left the list")

    def test_another_voting_key(self):
        v = self.session()
        v.keep()
        self.node.change_key(10, "XexampleNewKey")
        v.keep()
        self.assertEqual(v.lost(), [(p, o, "key") for p, o in self.NODE_10])
        self.assertTrue(any("changed its voting key  (6 votes: yes 5, abstain 1)" in x for x in v.changes()), v.changes())
        self.node.vote(self.ids["garden"], "yes", [10], ago=0)                      # it votes again with the new key
        v.keep()
        self.assertEqual(len(v.lost()), 6)                                          # that they were lost stays true
        self.assertEqual(sum("VOTES LOST" in x for x in v.changes()), 1)
        self.node.change_key(10, "XexampleThirdKey")
        v.keep()
        self.assertEqual(len(v.lost()), 7)
        self.assertEqual({why for _, _, why in v.lost()}, {"key"})

    def test_what_is_no_loss(self):
        v = self.session()
        v.keep()
        self.node.status[100] = "POSE_BANNED"                                       # a ban keeps the votes
        self.node.vote(self.ids["garden"], "no", [0], ago=0)                        # a new vote replaces the old one
        self.node.broken.add(self.ids["library"])                                   # the node did not answer
        del self.node.proposals[self.ids["lamp"]], self.node.votes[self.ids["lamp"]]                 # a proposal ran out
        v.keep()
        self.assertEqual(v.lost(), [])
        self.assertFalse(any("VOTES LOST" in x for x in v.changes()))
        self.assertEqual(self.written("lost"), [])

    def test_trend_and_history_add_up_to_absy(self):
        """bridge: 44 yes - 4 no = 40. Node 100 takes its no along (+1), 101 turns from no to yes (+2), evonode 211 votes yes (+4)."""
        h = self.ids["bridge"]
        v = self.session("--highlight", h[:8])
        for votes in self.node.votes.values():                  # all of it four days old
            for i, (what, t) in votes.items():
                votes[i] = (what, t - 4 * 86400)
        self.node.proposals[h]["CreationTime"] = self.node.now - 20 * 86400
        v.keep()
        move = lambda: v.st.trend[h][-1] - v.st.trend[h][0]
        self.assertEqual((v.row("example-bridge")["abs"], move()), (40, 0))
        self.node.leave(100)
        self.node.vote(h, "yes", [101], ago=60)
        self.node.vote(h, "yes", [211], ago=30)
        v.keep()
        self.assertEqual((v.row("example-bridge")["abs"], move()), (47, 7))
        self.assertEqual(self.node.votes[self.ids["library"]].get(100), None)
        self.assertEqual(v.st.trend[self.ids["library"]][-1] - v.st.trend[self.ids["library"]][0], 1)
        again = self.session("--highlight", h[:8])              # from the file
        again.keep()
        for x in (v, again):
            for r in x.snap["rows"]:
                self.assertEqual(sum(d for _, d in x.st.moves[r["hash"]]), r["abs"], r["name"])
                self.assertEqual(x.st.trend[r["hash"]][-1], r["abs"], r["name"])
                self.assertEqual(g.absy_series(x.st.moves[r["hash"]], self.node.now - 9 * 86400, time.time(), 40)[-1], r["abs"], r["name"])
            self.assertEqual(x.st.trend[h][0], 40)
            x.feed(b"\r")
            text = "\n".join(x.screen())
            self.assertRegex(text, r"dropped +\+2 +\+2 +\+2 +\+2")               # 1 lost, 1 replaced: 5 yes and 2 more make 7
            self.assertRegex(text, r"absY +\+7 +\+7 +\+7 +\+7")

    def test_a_vote_lost_and_cast_again(self):
        """The loss is seen after the new vote was cast: it must not count twice in between."""
        v = self.session()
        v.st.lost = {"a": (500, "key")}
        votes = {"a": (100, "p", "yes", 4, "n"), "b": (300, "p", "yes", 4, "n"), "c": (400, "p", "no", 4, "n")}
        self.assertEqual(g.timelines(v.st, votes), {("n", "p"): [(100, 4), (300, -4), (300, 4), (400, -8)]})

    def test_votes_that_come_back(self):
        v = self.session()
        v.keep()
        kept = {h: dict(x) for h, x in self.node.votes.items()}
        self.node.drop_votes(10)                                                    # still listed, same key: a node that is loading its votes
        v.keep()
        self.assertEqual(v.lost(), [(p, o, "node") for p, o in self.NODE_10])
        self.node.votes = kept
        v.keep()
        self.assertEqual(v.lost(), [])

    def test_the_reason_waits_for_the_node_list(self):
        v = self.session()
        v.keep()
        self.node.leave(100)
        with mock.patch.object(self.node, "rpc_masternode", side_effect=fakenode.NodeError("made-up trouble")):
            v.keep()
        self.assertEqual(v.lost(), [])
        v.keep()
        self.assertEqual({why for _, _, why in v.lost()}, {"left"})

    def test_many_nodes_in_one_line(self):
        v = self.session()
        v.keep()
        for i in range(100, 104):
            self.node.leave(i)
        self.node.leave(50)
        self.node.leave(51)
        v.keep()                                                # 4 * 2 no, 2 * 2 yes
        self.assertTrue(any("VOTES LOST: 6 nodes left the list  (12 votes: yes 4, no 8)" in x for x in v.changes()), v.changes())

    def test_the_changes_since_the_last_run(self):
        first = self.session("--highlight", self.ids["bridge"][:8]).start()
        self.assertFalse(any("LAST RUN" in x for x in first.changes()))
        self.node.now += 7200
        self.node.leave(100)                                    # while the screen is closed the recorder sees it
        self.node.status[101] = "POSE_BANNED"
        with mock.patch.object(g.time, "time", return_value=time.time() + 3600):
            self.session().keep()
            self.node.vote(self.ids["lamp"], "yes", [60, 61], ago=3600)
        with mock.patch.object(g.time, "time", return_value=time.time() + 7200):
            v = self.session("--highlight", self.ids["bridge"][:8]).start()
            told = v.changes()
            self.assertRegex(told[-1], r"^SINCE THE LAST RUN, \d\d-\d\d \d\d:\d\d, .* ago: 2 votes cast, 2 of 1 node lost$")
            self.assertEqual(told[-3], "-1N  example-bridge  → absY 41")            # then the --highlight proposal
            self.assertIn("+2Y  example-lamp  → absY 41  PASSED the threshold 39", told)
            self.assertIn("threshold 40 → 39", told)
            self.assertIn("VOTES LOST", told[-2])               # first the losses, at the time the recorder saw them
            self.assertAlmostEqual(v.st.events[-2][0], time.time() - 3600, delta=60)
            self.assertTrue(any(x.startswith("PoSe-BANNED: 1 masternode") for x in told))
            self.assertTrue(any(x.startswith("left the list: 1 masternode") for x in told))
            self.assertFalse(any("proposal" in x for x in told))
            self.assertOnScreen(v, "SINCE THE LAST RUN")
            self.assertEqual(v.st.alerts, [])
            again = self.session().start()
            self.assertEqual(len(again.changes()), 1)
            self.assertTrue(again.changes()[0].endswith("nothing changed"))

    def test_a_damaged_or_foreign_file(self):
        self.session().start()
        for text in ("", "{", "[]", '{"t":1}', '{"t":1,"thr":2,"nodes":[],"props":{}}', '{"t":1,"thr":2,"nodes":{"a":1},"props":{}}'):
            with self.subTest(text):
                with open(self.path + ".last", "w") as f:
                    f.write(text)
                with open(self.path, "a") as f:
                    f.write('["lost"]\n["lost",1,"other","x",["y"]]\n["lost",1,"left","x",["unknown"]]\n["key","x"]\n')
                v = self.session().start()
                self.assertEqual(v.changes(), [])
                self.assertEqual(v.lost(), [])

    def test_lost_votes_in_every_view(self):
        self.session().start()
        self.node.leave(100)
        self.node.change_key(10, "XexampleNewKey")
        for size in SIZES:
            v = self.session("--highlight", self.ids["library"][:8]).start()
            v.size(*size)
            for keys in (b"", b"\r", b"\x1bc", b"\x1bv", b"/lost\r", b"\r", b"\x1b\x1bp", b"n"):
                with self.subTest(size=size, keys=keys):
                    v.feed(keys)
                    v.screen()
        v = self.session().start()
        v.feed(b"v/lost\r")
        self.assertEqual(len(v.votes()), 8)
        v.feed(b"\r")
        self.assertOnScreen(v, "Dash Core dropped")
        groups = g.voters(v.st, v.row("example-library"), time.time())
        self.assertEqual(sum(x[0] for x in groups["yes"]), 54)                      # 55 without node 10
        self.assertEqual(sum(x[0] for x in groups["no"]), 4)
        self.assertNotIn("XexampleNewKey", [x[1] for x in groups["silent"]])        # a lost vote is no sign of an active node


class Alerts(Case):
    def alerts(self, v):
        before = len(v.st.alerts)
        v.poll()
        return [text for _, text, _ in v.st.alerts[before:]]

    def test_votes_and_threshold_of_the_highlighted_proposal(self):
        v = self.view("--highlight", self.ids["bridge"][:8])
        self.assertEqual(self.alerts(v), [])
        self.node.vote(self.ids["garden"], "no", [0])           # another proposal
        self.assertEqual(self.alerts(v), [])
        self.node.vote(self.ids["bridge"], "yes", [100])        # 45 - 3 = 42
        self.assertEqual(self.alerts(v), [])
        self.node.vote(self.ids["bridge"], "no", [100])         # 40 again
        self.assertEqual(self.alerts(v), ["example-bridge lost 2: absY 40 of 40, 0 above"])
        self.node.vote(self.ids["bridge"], "abstain", [200])    # 36
        self.assertIn("example-bridge FELL BELOW the threshold: absY 36 of 40, 4 short", self.alerts(v))
        self.node.vote(self.ids["bridge"], "yes", [200])
        self.assertIn("example-bridge PASSED the threshold: absY 40 of 40, 0 above", self.alerts(v))
        self.assertOnScreen(v, "example-bridge PASSED")
        v.feed(b"a")
        self.assertNotIn("PASSED", "\n".join(v.screen()[:8]))

    def test_the_cutoff_comes_near(self):
        v = self.view()                                         # 400 blocks of 150 s: 16.7 h
        self.assertEqual(self.alerts(v), [])
        self.node.tip = 20900 - 144                             # exactly 6 h
        self.assertEqual(self.alerts(v), ["CUTOFF in about 6 h, 144 blocks"])
        self.assertEqual(self.alerts(v), [])
        self.node.tip = 20900 - 24
        self.assertEqual(self.alerts(v), ["CUTOFF in about 1 h, 24 blocks"])
        self.node.tip = 20900
        self.assertEqual(self.alerts(v), ["CUTOFF: the trigger window is open"])


class Table(Case):
    def test_sort_by_every_column(self):
        v = self.view()
        raw = {"rank": lambda r: r["rank"], "proposal": lambda r: r["name"], "dash": lambda r: r["amount"], "absy": lambda r: r["abs"], "yes": lambda r: r["yes"],
               "no": lambda r: r["no"], "ab": lambda r: r["ab"]}
        v.screen()
        for name, start in list(v.st.table_at.items()):
            seen = []
            for turn in range(2):
                v.feed(b"\x1b[<0;%d;%dM" % (start + 2, v.st.vhead + 1))
                v.clock += 5
                with self.subTest(column=name, turn=turn):
                    rows = g.table_rows(v.st, v.snap["rows"])
                    self.assertEqual(len(rows), 8)
                    if name in raw:
                        got = [raw[name](r) for r in rows]
                        self.assertIn(got, (sorted(got), sorted(got, reverse=True)))
                        seen.append(got)
            if name in raw:
                self.assertEqual(seen[0], seen[1][::-1], name)          # the second click turns the order round
        v.feed(b"\x1b\x1b")
        self.assertEqual(v.table()[0], "garden")

    def test_filters(self):
        v = self.view()
        for typed, names in ((b"absy>40", ["garden", "library"]), (b"absy<20", ["past", "future"]), (b"no=5", ["library"]), (b"dash>40 twin", []),
                             (b"twin", ["twin-b", "twin-a"]), (b"status:short", ["lamp", "twin-b", "twin-a"]), (b"status=ended", ["past"]), (b"bbbbbb", ["twin-b"])):
            with self.subTest(typed):
                v.feed(b"/" + typed + b"\r")
                self.assertEqual(v.table(), names)
                self.assertOnScreen(v, "%d of 8 proposals" % len(names))
                v.feed(b"\x1b")
                self.assertEqual(len(v.table()), 8)

    def test_details_follow_the_order_of_the_table(self):
        v = self.view()
        v.feed(b"/status:short\r\r")
        self.assertOnScreen(v, "▶ 1 of 3  example-lamp")
        v.feed(b"\x1b[B")
        self.assertOnScreen(v, "▶ 2 of 3  example-twin-b")


class Votes(Case):
    def test_every_vote_is_listed_newest_first(self):
        v = self.view().feed(b"v")
        self.assertEqual(len(v.votes()), 231)                   # 60 + 60 + 15 + 39 + 20 + 20 + 3 + 14
        times = [x[0] for x in v.votes()]
        self.assertEqual(times, sorted(times, reverse=True))

    def test_filters(self):
        v = self.view().feed(b"v")
        for typed, count in ((b"no", 9), (b"abstain", 4), (b"evonode", 11), (b"mn no", 9), (b"proposal:lamp", 39), (b"proposal:bridge yes", 11), (b"vote=no proposal:library", 5),
                             (b"nothing-like-this", 0)):
            with self.subTest(typed):
                v.feed(b"/" + typed + b"\r")
                self.assertEqual(len(v.votes()), count)
                v.feed(b"\x1b")

    def test_space_shows_the_votes_of_one_proposal(self):
        v = self.view().feed(b"\x1b[B\x1b[B ")                  # the second row: the first Down selects the first one
        self.assertOnScreen(v, "LATEST VOTES on example-library")
        v.feed(b"v")
        self.assertEqual(len(v.votes()), 60)

    def test_who_has_not_voted_and_who_did(self):
        v = self.view("--highlight", self.ids["lamp"][:8])
        v.feed(b"p")                                            # nodes 0-38, five to an address: 7 * 5 + 4
        self.assertOnScreen(v, "weight 39 from 8 addresses")
        v.feed(b"n")
        # voted elsewhere: 39-59 (21), 100-104 (5) and the evonodes 200-210 (44)
        self.assertOnScreen(v, "weight 70 on 9 addresses")


class Blocks(Case):
    def fill(self, v, name):
        tip, depth = (v.snap["h"], 12) if name == "blocks" else (20000, 3)
        return g.read_sheet(self.node, v.st, name, tip, depth, 1000, lambda: None)

    def test_blocks(self):
        v = self.view().feed(b"b")
        self.fill(v, "blocks")
        items = v.votes()
        self.assertEqual([b[1] for b in items], list(range(20500, 20488, -1)))
        self.assertEqual([b[5]["txs"] for b in items[:5]], [1, 4, 3, 2, 1])        # the coinbase and height % 4 payments
        self.assertEqual({b[5]["gap"] for b in items}, {150})
        for i, b in enumerate(items):                                               # the next one of the same pool further down
            before = next((x for x in items[i + 1:] if x[2] == b[2]), None)
            if before:
                self.assertEqual(b[5]["again"], (b[0] - before[0], b[1] - before[1]))
        self.assertEqual(sum(1 for b in items if b[5]["again"]), 8)                 # not c2pool, and not the first one of ViaBTC, AntPool and the untagged
        self.assertEqual([b[2] for b in items[2:4]], ["AntPool", "c2pool"])         # 20498 % 4 = 2; 20497 has its own text
        v.feed(b"/txs>2\r")
        self.assertEqual(len(v.votes()), 6)

    def test_gap_to_the_block_before_of_the_same_pool(self):
        v = self.view()
        pools = {10: "A", 11: "B", 12: "A", 13: "A", 15: "B", 16: "B", 17: "A"}      # 14 is not read yet
        v.st.blocks = {h: (h * 1000, h, p, "", "%x" % h, dict(gap=0, again=None)) for h, p in pools.items()}
        g.block_items(v.st, "blocks", list(range(17, 9, -1)))
        self.assertEqual([(b[1], b[5]["gap"], b[5]["again"]) for b in v.st.sheet_items["blocks"]],
                         [(17, 1000, None), (16, 1000, (1000, 1)), (13, 1000, (1000, 1)), (12, 1000, (2000, 2)), (11, 1000, None)])
        self.assertEqual([g.gap_text(s) for s in (0, 105, 3599, 3600, 7530, 97200, -12)], ["0m00s", "1m45s", "59m59s", "1h00m", "2h05m", "27h00m", "-0m12s"])

    def test_pool_gap_in_filter_sort_and_details(self):
        v = self.view().feed(b"b")
        self.fill(v, "blocks")
        every = v.votes()
        v.feed(b"/pool-gap>5\r")
        self.assertEqual([b[1] for b in v.votes()], [b[1] for b in every if b[5]["again"] and b[5]["again"][0] >= 360])
        self.assertTrue(v.votes())
        v.feed(b"/\x15pool-gap<9999\r")
        self.assertEqual(len(v.votes()), 8)                      # those without one are neither above nor below
        for pool, line, text in ((b"c2pool", " gap median 2.5 min", "c2pool, no earlier block of it in the list"),
                                 (b"antpool", "3 blocks · pool-gap median 10.0 min", "AntPool, its block before: 20,494, 10m00s and 4 blocks earlier")):
            v.feed(b"/\x15pool:" + pool + b"\r")
            self.assertTrue(any(line in x for x in v.screen()), pool)
            v.feed(b"\r")
            self.assertTrue(any(text in x for x in v.screen()), pool)
            v.feed(b"\r")
        v.feed(b"/\x15\r")
        v.st.vsort = ("pool-gap", False)
        self.assertEqual([bool(b[5]["again"]) for b in v.votes()], [True] * 8 + [False] * 4)

    def test_to_the_block_before_of_the_same_pool(self):
        """Every fourth block is of the same pool: 20500, 20496, 20492."""
        v = self.view().feed(b"b")
        self.fill(v, "blocks")
        at = lambda: next(b[1] for b in v.votes() if b[4] == v.st.vsel)
        self.assertTrue(any("older/newer block of this pool" in x for x in v.screen()))
        for key, height in ((b"g", 20496), (b"g", 20492), (b"g", 20492), (b"G", 20496), (b"G", 20500), (b"G", 20500)):
            v.feed(key)
            self.assertEqual(at(), height)
        v.feed(b"s")                                             # another order: still the block before in time
        v.feed(b"g")
        self.assertEqual(at() % 4, 0)
        v.feed(b"\x1b[H")
        first = at()
        v.feed(b"\r")
        v.feed(b"g")                                             # on the page of a block as well
        self.assertEqual((at(), v.st.vdetail), (first - 4, True))
        self.assertTrue(any("block %s" % g.num(first - 4) in x for x in v.screen()))
        v.st.btop = 3                                            # it was scrolled down: the other one starts at its top
        self.assertTrue(g.same_pool(v.st, False))
        self.assertEqual((at(), v.st.btop), (first, 0))

    def test_g_is_home_elsewhere(self):
        v = self.view().feed(b"\x1b[B\x1b[B")
        v.feed(b"G")
        last = v.st.highlight
        v.feed(b"g")
        self.assertNotEqual(v.st.highlight, last)
        self.assertEqual(v.st.highlight, v.snap["rows"][0]["hash"])
        v.feed(b"b")
        self.fill(v, "blocks")
        v.feed(b"/g")                                            # typed, it goes into the filter
        self.assertEqual(v.st.vfilter, "g")

    def test_a_replaced_block_is_read_again(self):
        v = self.view().feed(b"b")
        self.fill(v, "blocks")
        self.node.forks[20500] = "f" * 64
        self.node.tip = 20501
        v.poll()
        self.fill(v, "blocks")
        self.assertEqual([b[4] for b in v.votes()[:2]], [fakenode.block_hash(20501), "f" * 64])

    def test_superblocks(self):
        v = self.view().feed(b"B")
        self.fill(v, "superblocks")
        self.assertEqual([(b[1], b[5]["count"], b[5]["paid"], b[5]["used"], b[5]["unused"]) for b in v.votes()],
                         [(20000, 1, 25.0, 25.0, 75.0), (19000, 1, 10.0, 10.0, 90.0), (18000, 0, 0.0, 0.0, 100.0)])

    def test_titles_stand_over_their_columns(self):
        v = self.view()
        for key, name, row, ends, starts in ((b"b", "blocks", " 20499 ", {"gap": "2m30s", "pool-gap": "10m00s", "txs": " 4 ", "size": " 0.9 "}, {"height": "20499", "pool": "Xexamp", "lock": "yes", "miner": "untagged, pays"}),
                                             (b"B", "superblocks", " 20000 ", {"paid": "25.00", "budget": "100.00", "used": "25.0%", "unused": "75.00"},
                                              {"height": "20000", "pool": "Example", "miner": "/Example Pool/"})):
            v.feed(key)
            self.fill(v, name)
            lines = v.screen()
            head = next(x for x in lines if "height" in x and "miner" in x)
            line = next(x for x in lines[lines.index(head):] if row in x)
            for title, text in ends.items():
                self.assertEqual(head.index(title) + len(title), line.index(text) + len(text.rstrip()), (title, head, line))
            for title, text in starts.items():
                self.assertEqual(head.rindex(title), line.index(text), (title, head, line))
            v.feed(key)

    def test_payments_that_can_not_be_told_from_the_rewards(self):
        self.node.paid[20000].append(("XexampleOdd", 1.00000001))
        v = self.view().feed(b"B")
        self.fill(v, "superblocks")
        self.assertEqual((v.votes()[0][5]["count"], round(v.votes()[0][5]["paid"], 8)), (-1, 26.00000001))

    def test_payouts_and_transactions(self):
        v = self.view().feed(b"B")
        self.fill(v, "superblocks")
        v.feed(b"\x1b[H\x1b[B\r")                               # 19000, which paid the proposal that is over
        b = v.votes()[1]
        v.st.txs[b[4]] = g.read_txs(self.node, b[4])
        text = "\n".join(v.screen())
        self.assertRegex(text, r"10\.00000000 +XexamplePast +proposal example-past")
        self.assertRegex(text, r"0\.75012345 +XexampleMasternode +masternode " + fakenode.digest("protx 7")[:12])
        self.assertRegex(text, r"0\.45098765 +- +Platform credit pool")
        self.assertRegex(text, r"XexampleMiner0 +miner")
        self.assertIn("1 TRANSACTIONS  1 coinbase", text)

    def test_payouts_of_a_p2pool_block(self):
        v = self.view().feed(b"b")
        self.fill(v, "blocks")
        v.feed(b"/pool:c2pool\r\r")
        b = v.votes()[0]
        v.st.txs[b[4]] = g.read_txs(self.node, b[4])
        text = "\n".join(v.screen())
        for line in (r"0\.45098765 +- +Platform credit pool", r"0\.00000001 +XexampleDonation +P2Pool donation", r"0\.00000000 +- +share chain reference \(p2pool\)",
                     r"0\.00000000 +- +data, no payout", r"XexampleMiner1 +miner", r"XexampleMasternode +masternode "):
            self.assertRegex(text, line)
        self.assertEqual(text.count("Platform credit pool"), 1)
        self.assertEqual([g.output_kind(x) for x in ("6a28" + "00" * 39, "76a914" + "00" * 20 + "88ac", "")], ["data, no payout", "", ""])


class MinerNames(unittest.TestCase):
    def test_tags_among_random_bytes(self):
        height, clock = b"\x03\x01\x02\x03", b"\x04\xdf\xa1Qf"      # the bytes of the time can make up a letter
        for script, tag, pool in (
                (height + b"\x12/ViaBTC/Mined by some-one/\x2c\xfa\xbemm" + bytes(44), "/ViaBTC/Mined by some-one/", "ViaBTC"),
                (height + clock + b"/poolin.com/\x84\x82", "/poolin.com/", "poolin.com"),
                (height + clock + b"/poolin.com/8<f\xe8\xb4\xb6\xc6", "/poolin.com/", "poolin.com"),
                (height + b"\xaf\x01/Binance/1\\\xc5\x9b\x8f", "/Binance/", "Binance"),
                (height + b"/IRf\x00\x00\x01/Mining-Dutch/-32", "/Mining-Dutch/-32", "Mining-Dutch"),
                (height + b"\x04\x01\x02\x03fMined by AntPool \x00\x01", "Mined by AntPool", "AntPool"),
                (height + clock + "七彩神仙鱼".encode() + b"\x00", "F2Pool 七彩神仙鱼", "F2Pool"),
                (height + b"\x04\x01\x02\x03f\x08\x9d\xf4OSMA3d.TbI\x01", "OSMA", "OSMA"),
                (height + b"\x01cyberpool.io\x02", "cyberpool.io", "CyberPool"),
                (height + b"/P2Pool-DASH/c2pool/\x00", "/P2Pool-DASH/c2pool/", "c2pool"),
                (height + b"/P2Pool-DASH/\x00", "/P2Pool-DASH/", "P2Pool"),
                (height + b"/zpool.ca/\xc3\xa9Q<", "/zpool.ca/", "zpool.ca")):
            with self.subTest(tag):
                got = g.coinbase_tag(script.hex())
                self.assertEqual((got, g.pool_of(got)), (tag, pool))

    def test_no_text_at_all(self):
        self.assertEqual(g.coinbase_tag((b"\x03\x01\x02\x03\x04\xe6\xf7Pf\x08\x0f\xf5\xf1\xcf\xd7+3\x02").hex()), "")
        self.assertEqual(g.pool_of("untagged, pays XexampleMinerAddress000001"), "Xexamp…0001")


class Screen(Case):
    KEYS = (b"\x1b[B", b"\x1b[A", b"\x1b[6~", b"\x1b[5~", b"\x1b[F", b"\x1b[H", b"\x1b[C", b"\x1b[D", b"s", b"r", b"=", b"/", b"x", b"\x7f", b"\r", b"\x1b", b" ", b" ", b"\t", b"\t", b"\x1b[Z",
            b"c", b"v", b"b", b"B", b"p", b"n", b"\x1b[<0;5;9M", b"\x1b[<64;5;9M", b"\x1b[<65;5;20M", b"a", b"h", b"f")

    def test_no_view_breaks_at_any_size(self):
        """Every key from every view; screen() checks the width and height of each frame."""
        for size in SIZES:
            for view in (b"", b"\r", b"c", b"v", b"b", b"B", b"p", b"n", b"\t", b"v\r", b"/exa\r"):
                with self.subTest(size=size, view=view):
                    v = View(self.node)
                    v.size(*size)
                    v.feed(view)
                    for k in self.KEYS:
                        v.feed(k)

    def test_h_gives_the_whole_screen_to_the_view(self):
        for size in SIZES:
            for view in (b"", b"\r", b"c", b"v", b"B", b"p", b"v\r"):
                with self.subTest(size=size, view=view):
                    v = View(self.node)
                    v.size(*size)
                    v.feed(view)
                    full = v.screen()
                    bar = len(g.key_bar(v.st, v.args, g.Paint(False), *size))
                    self.assertTrue(full[-1].endswith("q quit"))
                    self.assertTrue(full[-bar - 1].startswith("updated"))
                    v.feed(b"h")
                    bare = v.screen()
                    self.assertTrue(bare[-1].startswith("h shows the keys · updated"))        # one line instead of the bar
                    self.assertFalse(any("q quit" in x for x in bare))
                    v.feed(b"h")
                    self.assertEqual(v.screen(), full)

    def test_more_lines_without_the_keys(self):
        v = self.view()
        v.size(157, 40)
        v.feed(b"v")
        lines = lambda: sum(1 for x in v.screen() if "example-" in x)
        bar, before = len(g.key_bar(v.st, v.args, g.Paint(False), 157, 40)), lines()
        self.assertGreaterEqual(bar, 2)
        v.feed(b"h")
        self.assertEqual(lines(), before + bar)
        v.feed(b"/h")                                           # typed, it belongs to the filter
        self.assertEqual((v.st.vfilter, v.st.bare), ("h", True))
        self.assertTrue(v.screen()[-1].startswith("Enter keeps the filter   Esc clears it"))

    def test_c2pool_is_purple_everywhere(self):
        mine = self.node.propose("c2pool-example", 1)
        self.node.vote(mine, "yes", range(150, 170), ago=600)
        for fx in (True, False):                                # 256 colours, or the basic ones of a video feed
            own = g.EPIC["name"] if fx else "35;1"
            for view, words in ((b"", {"c2pool-example"}), (b"v", {"c2pool-example"}), (b"/c2pool\r\r", {"c2pool-example"}), (b"b", {"c2pool 8%", "c2pool", "/P2Pool-DASH/c2pool/"})):
                v = self.view()
                v.st.fx_256 = fx
                v.feed(view)
                if view == b"b":
                    g.read_sheet(self.node, v.st, "blocks", 20500, 12, 1000, lambda: None)
                seen = set()
                for line in v.raw():
                    cells = g.cells_of(line)
                    text = "".join(ch or "\0" for ch, _ in cells)
                    for m in re.finditer(r"\S*c2pool\S*(?: \d+%)?", text):
                        with self.subTest(view=view, fx=fx, word=m.group()):
                            codes = {cells[i][1] for i in range(*m.span())}
                            self.assertTrue(codes == {own} or all("48;5" in c for c in codes), codes)
                            seen.add(m.group())
                self.assertTrue(words <= seen, (view, seen))
            row = next(x for x in v.raw() if " 20497 " in x)      # the whole line
            self.assertEqual({c for ch, c in g.cells_of(row.rstrip()) if ch.strip()}, {own})

    def test_names_from_the_network(self):
        h = self.node.propose("evil\x1b[31m\x1b]0;title\x07\x9b2J\r\n漢字🎉" + "ю" * 40, 1)
        self.node.vote(h, "yes", range(100, 170))               # the first row
        for size in SIZES:
            for view in (b"", b"\r", b"v", b"/evil\r"):
                with self.subTest(size=size, view=view):
                    v = View(self.node)
                    v.size(*size)
                    v.feed(view)
                    v.screen()
                    left = re.sub(r"\x1b\[[0-9;]*m", "", "\n".join(v.raw()))        # the colours of the view itself
                    self.assertEqual(re.findall(r"[\x00-\x09\x0b-\x1f\x7f-\x9f]", left), [])
        self.assertNotIn("\x1b[31mevil", "\n".join(v.raw()))

    def test_only_reading_commands(self):
        v = self.view()
        for name in ("blocks", "superblocks"):
            g.read_sheet(self.node, v.st, name, 20500 if name == "blocks" else 20000, 3, 1000, lambda: None)
        g.read_txs(self.node, fakenode.block_hash(20500))
        self.assertLessEqual({command(c) for c in self.node.calls}, READ_ONLY)


class Program(unittest.TestCase):
    """The program itself with fake-dash-cli in place of dash-cli."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = d.name
        self.log = os.path.join(d.name, "log")
        self.env = dict(os.environ, FAKE_LOG=self.log, FAKE_MODE=os.path.join(d.name, "mode"), FAKE_NOW=str(time.time()), COLUMNS="157", LINES="54", TERM="xterm")
        self.mode("ok")
        self.command = [sys.executable, PROGRAM, "--cli", "%s %s" % (sys.executable, os.path.join(HERE, "fake-dash-cli")), "--zmq", "off"]

    def mode(self, word):
        with open(self.env["FAKE_MODE"], "w") as f:
            f.write(word)

    def run_once(self, *options):
        return subprocess.run(self.command + list(options), env=self.env, stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", timeout=60)

    def tearDown(self):
        if os.path.exists(self.log):
            with open(self.log) as f:
                self.assertLessEqual({command(x.split()) for x in f}, READ_ONLY)

    def test_one_frame(self):
        r = self.run_once("--once", "--history", "off")
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertIn("threshold 40", r.stdout)
        self.assertRegex(r.stdout, r"4 example-lamp .* short 1 ")
        self.assertNotIn("\x1b", r.stdout)

    def test_a_node_in_trouble(self):
        for word in ("error", "nothing", "half"):
            with self.subTest(word):
                self.mode(word)
                r = self.run_once("--once", "--history", "off")
                self.assertNotEqual(r.returncode, 0)
                self.assertNotIn("Traceback", r.stdout + r.stderr)
                self.assertTrue((r.stdout + r.stderr).strip())

    def test_record(self):
        path = os.path.join(self.dir, "votes.jsonl")
        for new in (231, 0):
            r = self.run_once("--record", "--history", path)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("%d new votes, 231 in all" % new, r.stdout)
        self.assertFalse(os.path.exists(path + ".last"))        # only a session in a terminal leaves that

    def test_two_sessions_with_a_history(self):
        path = os.path.join(self.dir, "votes.jsonl")
        for mode, text in (("ok", "example-garden"), ("left", "SINCE THE LAST RUN")):
            self.mode(mode)
            pid, fd = pty.fork()
            if pid == 0:
                os.execvpe(self.command[0], self.command + ["--no-anim", "--history", path], self.env)
            fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", 54, 157, 0, 0))
            out, end = bytearray(), time.time() + 30
            with contextlib.suppress(OSError):
                while time.time() < end:
                    if select.select([fd], [], [], 0.1)[0]:
                        out.extend(os.read(fd, 65536))
                    if text.encode() in out and b"scanned" in out:
                        os.write(fd, b"q")
            self.assertEqual(os.waitpid(pid, 0)[1], 0)
            os.close(fd)
            shown = out.decode("utf-8", "replace")
            self.assertIn(text, shown)
            self.assertNotIn("Traceback", shown)
            self.assertTrue(os.path.exists(path + ".last"))
        self.assertIn("0 votes cast, 8 of 2 nodes lost", shown)
        self.assertIn("changed its voting key", shown)

    def test_a_session_in_a_terminal(self):
        pid, fd = pty.fork()
        if pid == 0:
            os.execvpe(self.command[0], self.command + ["--no-anim", "--history", "off", "--demo-alert"], self.env)
        self.addCleanup(os.close, fd)
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", 54, 157, 0, 0))
        out = bytearray()

        def wait(text, seconds=30):
            end = time.time() + seconds
            while text.encode() not in out:
                self.assertLess(time.time(), end, "no %r in: %s" % (text, bytes(out[-1500:]).decode("utf-8", "replace")))
                if select.select([fd], [], [], 0.1)[0]:
                    out.extend(os.read(fd, 65536))

        def press(keys, text):
            del out[:]
            os.write(fd, keys)
            wait(text)

        wait("scanned")
        self.assertEqual(out.count(b"\x07"), 1)                 # the test alert
        press(b"a", "example-garden")
        press(b"/twin\r", "2 of 8 proposals")
        press(b"\x1b", "example-lamp")
        press(b"v", "open the vote")
        press(b"b", "20,500")
        press(b"b", "example-lamp")
        self.mode("slow")                                       # the keys work while the node is slow
        press(b"\x1b[B\r", "other proposals")
        press(b"\r", "example-lamp")
        del out[:]
        os.write(fd, b"q")
        end = time.time() + 10
        with contextlib.suppress(OSError):                      # the terminal closes with the program
            while time.time() < end:
                if select.select([fd], [], [], 0.1)[0]:
                    out.extend(os.read(fd, 65536))
        self.assertEqual(os.waitpid(pid, 0)[1], 0)
        self.assertIn(b"\x1b[?1049l", out)                      # the screen the shell had is back
        self.assertNotIn(b"Traceback", out)


class Options(unittest.TestCase):
    def test_wrong_ones_are_refused(self):
        for bad in (["--interval", "0"], ["--blocks", "0"], ["--rows", "-1"], ["--new-days", "nan"], ["--zmq", "nonsense"], ["--record", "--history", "off"]):
            with self.subTest(bad), mock.patch.object(sys, "argv", ["govwatch"] + bad), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as e:
                    g.parse_args()
                self.assertEqual(e.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
