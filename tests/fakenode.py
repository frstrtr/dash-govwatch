"""A made-up Dash node for the tests: every name, address, hash and vote in it is invented.

The answers have the form of Dash Core's RPC interface (`dash-cli help gobject`, `help masternode`, `help getblock`).
The sums a node works out itself, the vote counts and the threshold, are added up here from the single votes and nodes.
"""
import copy
import hashlib
import json

CYCLE, WINDOW, TIP, SPACING = 1000, 100, 20500, 150      # the last superblock is 20000, the next one 21000, its cutoff 20900
BUDGET = 100.0
SUBSIDY, MASTERNODE, CREDIT_POOL = 1.70123456, 0.75012345, 0.45098765     # rewards are hardly ever whole hundredths, proposals ask for those
MINERS = ("/Example Pool/", "/ViaBTC/made-up/", "Mined by AntPool example", "")
OWN = {20497: "/P2Pool-DASH/c2pool/"}       # blocks with a text of their own
SCRIPTS = {"": "6a", "reference": "6a28" + "ab" * 40, "data": "6a04" + "cd" * 4}          # outputs without an address
DONATION = ("XexampleDonation", "76a91420cb5c22b1e4d5947e5c112c7696b51ad9af3c6188ac")


class NodeError(RuntimeError):
    """What dash-cli reports as an error."""


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def block_hash(height):
    return digest("block %d" % height)


class Node:
    """200 masternodes (0-199, one vote each) and 50 evonodes (200-249, four each): 400 votes, so the threshold is 40."""

    def __init__(self, now):
        self.now, self.tip, self.budget = int(now), TIP, BUDGET
        self.status = {i: "ENABLED" for i in range(250)}
        self.proposals, self.votes, self.triggers, self.calls = {}, {}, {}, []
        self.paid = {}          # superblock -> [(address, DASH)]
        self.forks = {}         # height -> another hash, for a block that was replaced
        self.keys = {}          # node -> its new voting address
        self.broken = set()     # proposals whose votes can't be read

    # ---- what a test changes
    def propose(self, name, amount, first=21000, last=21000, address=None, hash=None, slack=0, created=None):
        """A proposal paid from superblock `first` to `last`; its payment window opens `slack` seconds after the first one."""
        h = hash or digest("proposal " + name)
        data = {"type": 1, "name": name, "url": "https://proposals.example/" + h[:8], "payment_address": address or "XexampleAddress" + h[:12],
                "payment_amount": amount, "start_epoch": self.time(first) + slack, "end_epoch": self.time(last) - (0 if slack else -3600)}
        self.proposals[h] = {"Hash": h, "CollateralHash": digest("fee " + name), "ObjectType": 1, "DataString": json.dumps(data),
                             "CreationTime": created if created is not None else self.time(first) - 20 * 86400}
        self.votes[h] = {}
        return h

    def vote(self, proposal, outcome, nodes, ago=86400):
        for i in nodes:
            self.votes[proposal][i] = (outcome, self.now - ago)

    def drop_votes(self, i):
        for votes in self.votes.values():
            votes.pop(i, None)

    def leave(self, i):
        """Its collateral is spent: Dash Core drops the node and its votes."""
        del self.status[i]
        self.drop_votes(i)

    def change_key(self, i, address):
        """Another voting key: Dash Core drops the votes signed with the old one."""
        self.keys[i] = address
        self.drop_votes(i)

    # ---- the node itself
    @staticmethod
    def weight(i):
        return 4 if i >= 200 else 1

    @staticmethod
    def outpoint(i):
        return "%s-%d" % (digest("node %d" % i), i % 2)

    def time(self, height):
        return self.now - 60 - (TIP - height) * SPACING

    def threshold(self):
        return sum(self.weight(i) for i, s in self.status.items() if s == "ENABLED") // 10

    def counted(self, h):
        n = {o: sum(self.weight(i) for i, (what, _) in self.votes[h].items() if what == o) for o in ("yes", "no", "abstain")}
        return dict(self.proposals[h], AbsoluteYesCount=n["yes"] - n["no"], YesCount=n["yes"], NoCount=n["no"], AbstainCount=n["abstain"])

    def height_of(self, bh):
        for h in range(self.tip, max(-1, self.tip - 12000), -1):
            if bh in (block_hash(h), self.forks.get(h)):
                return h
        raise NodeError("Block not found")

    def transactions(self, height):
        """The coinbase, then height % 4 payments with a fee of 0.0001 DASH each."""
        text = OWN.get(height, MINERS[height % 4])
        fees = height % 4 * 0.0001
        outs = [("XexampleMiner%d" % (height % 4), round(SUBSIDY + fees - MASTERNODE - CREDIT_POOL, 8)), ("XexampleMasternode", MASTERNODE), ("", CREDIT_POOL)] + self.paid.get(height, [])
        if "P2Pool" in text:
            outs += [(DONATION[0], 0.00000001), ("reference", 0.0), ("data", 0.0)]
        put = lambda a, v: {"value": v, "scriptPubKey": {"type": "nulldata", "hex": SCRIPTS[a]} if a in SCRIPTS else {"address": a, "hex": DONATION[1] if a == DONATION[0] else "76a9"}}
        txs = [{"txid": digest("coinbase %d" % height), "type": 5, "size": 300, "vin": [{"coinbase": "03aabbcc" + text.encode().hex()}],
                "vout": [put(*o) for o in outs], "instantlock_internal": False}]
        for n in range(height % 4):
            txs.append({"txid": digest("tx %d %d" % (height, n)), "type": 0, "size": 200 + n, "vin": [{}], "vout": [put("XexamplePayee", 2.5), put("XexampleChange", 1.0)],
                        "fee": 0.0001, "instantlock_internal": True})
        return txs

    def __call__(self, *args):
        self.calls.append(tuple(str(a) for a in args))
        name, rest = str(args[0]), list(args[1:])
        try:
            answer = getattr(self, "rpc_" + name)
        except AttributeError:
            raise NodeError("Method not found: " + name) from None
        return copy.deepcopy(answer(*rest))

    def rpc_getblockcount(self):
        return self.tip

    def rpc_getblockhash(self, height):
        height = int(height)
        if not 0 <= height <= self.tip:
            raise NodeError("Block height out of range")
        return self.forks.get(height) or block_hash(height)

    def rpc_getblockheader(self, bh):
        h = self.height_of(bh)
        return {"hash": bh, "height": h, "time": self.time(h)}

    def rpc_getblock(self, bh, verbosity=1):
        h = self.height_of(bh)
        txs = self.transactions(h)
        return {"hash": bh, "height": h, "time": self.time(h), "nTx": len(txs), "size": sum(t["size"] for t in txs), "difficulty": 1234.5,
                "chainlock": h < self.tip, "previousblockhash": self.rpc_getblockhash(h - 1), "tx": txs if int(verbosity) == 2 else [t["txid"] for t in txs]}

    def rpc_getrawtransaction(self, txid, _verbose, bh):
        return next(t for t in self.transactions(self.height_of(bh)) if t["txid"] == txid)

    def rpc_getblockstats(self, height):
        return {"height": int(height), "subsidy": int(round(SUBSIDY * 1e8)), "totalfee": int(height) % 4 * 10000}

    def rpc_getsuperblockbudget(self, _height):
        return self.budget

    def rpc_getgovernanceinfo(self):
        nxt = (self.tip // CYCLE + 1) * CYCLE
        return {"fundingthreshold": self.threshold(), "governancebudget": self.budget, "superblockcycle": CYCLE, "superblockmaturitywindow": WINDOW,
                "lastsuperblock": nxt - CYCLE, "nextsuperblock": nxt}

    def rpc_getzmqnotifications(self):
        return []

    def rpc_masternode(self, what, how=None):
        if what == "count":
            on = [i for i, s in self.status.items() if s == "ENABLED"]
            kind = lambda evo: {"total": sum(1 for i in self.status if (i >= 200) == evo), "enabled": sum(1 for i in on if (i >= 200) == evo)}
            return {"total": len(self.status), "enabled": len(on), "detailed": {"regular": kind(False), "evo": kind(True)}}
        if what == "list" and how == "status":
            return {self.outpoint(i): s for i, s in self.status.items()}
        if what == "list" and how == "json":        # five nodes in a row share a voting address
            return {self.outpoint(i): {"proTxHash": digest("protx %d" % i), "type": "Evo" if i >= 200 else "Regular", "status": s,
                                       "votingaddress": self.keys.get(i, "XexampleVoter%02d" % (i // 5)), "payee": "XexamplePayee%d" % i} for i, s in self.status.items()}
        if what == "payments":
            return [{"height": self.height_of(how), "masternodes": [{"proTxHash": digest("protx 7"), "payees": [
                {"address": "XexampleMasternode", "amount": 75012345}, {"address": "", "amount": 45098765}]}]}]
        raise NodeError("masternode " + what)

    def rpc_gobject(self, what, *rest):
        if what == "count":
            return {"votes": sum(len(v) for v in self.votes.values())}
        if what == "list":
            return {h: self.counted(h) for h in self.proposals} if rest[1] == "proposals" else self.triggers
        if what == "getcurrentvotes":
            if rest[0] in self.broken:
                raise NodeError("made-up trouble")
            return {digest("vote %s %d %s %d" % (rest[0], i, v, t)): "%s:%d:%s:funding:%d" % (self.outpoint(i), t, v, self.weight(i))
                    for i, (v, t) in self.votes[rest[0]].items()}
        raise NodeError("gobject " + what)


def example(now):
    """The proposals most tests use. By hand, with a threshold of 40 and a budget of 100 DASH:

    garden   60 DASH  60 yes            = 60   passes, 60 of 100 DASH taken
    library  50 DASH  55 yes -  5 no    = 50   passes, but 60 + 50 > 100: passed over
    bridge   40 DASH  11 evo * 4 -  4   = 40   exactly at the threshold, 60 + 40 = 100: fits
    lamp      5 DASH  39 yes            = 39   one short
    twin-a, twin-b    20 yes each       = 20   equal: the greater hash first
    future            starts at 23000          later
    past     10 DASH  paid at 19000, missed at 20000, over now
    """
    n = Node(now)
    p = n.propose
    ids = dict(garden=p("example-garden", 60), library=p("example-library", 50), bridge=p("example-bridge", 40), lamp=p("example-lamp", 5),
               twin_a=p("example-twin-a", 5, hash="aa" * 32), twin_b=p("example-twin-b", 5, hash="bb" * 32),
               future=p("example-future", 5, 23000, 23000, created=n.time(20400)), past=p("example-past", 10, 19000, 20000, address="XexamplePast"))
    n.vote(ids["garden"], "yes", range(60))
    n.vote(ids["library"], "yes", range(55))
    n.vote(ids["library"], "no", range(100, 105))
    n.vote(ids["bridge"], "yes", range(200, 211))
    n.vote(ids["bridge"], "no", range(100, 104), ago=1800)
    n.vote(ids["lamp"], "yes", range(39), ago=7200)
    n.vote(ids["twin_a"], "yes", range(20))
    n.vote(ids["twin_b"], "yes", range(20))
    n.vote(ids["future"], "yes", range(3))
    n.vote(ids["past"], "yes", range(10))
    n.vote(ids["past"], "abstain", range(10, 14))
    n.paid[19000] = [("XexamplePast", 10.0)]
    n.paid[20000] = [("XexampleOther", 25.0)]
    return n, ids
