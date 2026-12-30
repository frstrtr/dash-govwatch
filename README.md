# dash-govwatch

Live terminal view of Dash governance: every current proposal with its absolute
yes votes against the funding threshold, the budget fill for the next
superblock, a countdown to the superblock trigger cutoff, the latest
masternode / evonode votes, and what changed while you watch: new proposals,
threshold crossings, nodes banned or back from a PoSe ban.

![govwatch](docs/screenshot.png)

[![A block mined by c2pool: the snake eats c2pool, then the view comes back with fireworks](docs/demo-c2pool.gif)](docs/demo.mp4)

▶ [Full demo video, 53 s with music](docs/demo.mp4): every animation in turn, then the keys and the details of a proposal, recorded in a terminal on a live mainnet node.
The events in the demo are replayed, not real, and so are the miner tags (`--demo-miner`).

- **Read-only.** It only runs `dash-cli` queries (`getblockcount`, `getblockhash`,
  `getblockheader`, `getblock`, `getblockstats`, `getrawtransaction`, `getgovernanceinfo`,
  `getsuperblockbudget`, `getzmqnotifications`, `gobject count / list / getcurrentvotes`,
  `masternode count / list / payments`) and listens to the node's ZMQ
  notifications when they are set up. It never votes and never writes to the node.
- **Real time.** With ZMQ, a new block, vote or governance object refreshes the
  view within about 2 s; `dash-cli` polling every 30 s stays as the fallback.
- **Every detail one key away.** `Enter` opens a proposal or a single vote in full, with the node
  that cast it and all of its votes; the changes and the votes scroll and open on the whole screen
  (see [Keys](#keys)).
- **No dependencies.** Python 3 standard library only (tested with Python 3.12
  and Dash Core 24.0.7).
- **Optional video stream.** `govstream.py` renders the same view in colour and
  sends it to YouTube Live (or any RTMP ingest) with ffmpeg.

## Setting it up

- [docs/DEPLOY.md](docs/DEPLOY.md): every variant step by step (terminal, instant updates, video file,
  live stream, background service, music), each with a check, and what to do when something is wrong
- [docs/agent-prompt.md](docs/agent-prompt.md): a prompt for an AI agent that deploys the variants you choose

## Terminal view

Run it where `dash-cli` can reach a synced Dash Core node:

```sh
python3 govwatch.py                                    # live view, refresh every 30 s, q quits
python3 govwatch.py --highlight fef74843               # mark one proposal (hash prefix)
python3 govwatch.py --cli "dash-cli -datadir=/data"    # custom dash-cli command
python3 govwatch.py --once --no-color                  # print one plain frame and exit
python3 govwatch.py --csv gov.csv                      # also append every refresh to a CSV file
python3 govwatch.py --interval 60 --tempo-every 600    # ask the node less often (defaults 30 s and 300 s)
python3 govwatch.py --rows 20                          # show at most 20 proposals
python3 govwatch.py --new-days 14                      # mark proposals of the last 14 days as NEW (default 7, 0 = off)
python3 govwatch.py --once --color | less -R           # keep the colours in a pipe
```

Times are UTC. `--utc-offset H` adds a local clock next to UTC.

The header also shows who mined the newest block and the last superblock, read
from the readable part of the coinbase script (for example `/P2Pool-DASH/c2pool/`);
the superblock miner stays on screen until the next superblock. The text is read as
UTF-8, so F2Pool's `七彩神仙鱼` signature is recognised and shown as `F2Pool`
(the video feed keeps only the ASCII part). A block with no coinbase text shows its
first payout address instead (`untagged, pays Xabcde…wxyz`).

## Live animations

Each event plays a short full-screen animation over the view (on a terminal, in
256 colours; the stream feed uses the basic colours):

| Event | Animation |
|---|---|
| new block | small fireworks and a banner with the block's miner |
| block mined by c2pool | the longest show: the view dims, a snake eats the letters c 2 p o o l across the screen, then the view comes back cell by cell with fireworks |
| new No vote | a pac-man eats that proposal's row and a ghost puts it back |
| proposal crosses the threshold or enters the trigger, new trigger | big fireworks; fountains rise from the proposal's bar |
| the `--highlight` proposal crosses | the biggest, flashing show |
| voting deadline (trigger window opens) | crackling fireworks and a full-screen strobe |
| superblock mined | the finale: flashing fireworks, strobe, and the superblock miner |
| opening or closing the details, or a list on the whole screen | the letters fall and pile up at the bottom, as in the DOS virus Cascade; when the last one is down, the heap drops out of the screen and the letters of the new view fall in from above; any key skips it (terminal only) |

| No vote | Superblock |
|---|---|
| ![pac-man on a No vote](docs/demo-novote.gif) | ![superblock](docs/screenshot-superblock.png) |

The No vote is staged. The superblock and its miner are real, and its show is replayed (`--demo-fx superblock`).

```sh
python3 govwatch.py --demo-anim                        # a small, a big and the biggest show at start
python3 govwatch.py --demo-fx all --demo-novote DCG --demo-cross pshenmic --demo-miner /P2Pool-DASH/c2pool/
                    # every animation once (the recorded demo): pac-man on DCG, threshold shows on the
                    # pshenmic proposals, c2pool shown as the miner of the newest block and the superblock
python3 govwatch.py --no-anim                          # no animations
```

While it runs, `f` fires a show on demand (see [Keys](#keys)). The view follows terminal resizes at
once; on narrow terminals the trend column goes first, then poll and 1h/6h, then
the big digits.

## Keys

The lines at the bottom of the screen show the keys that work right now; they change with the view.
`h` hides them, so the view gets the whole screen, and shows them again; `--hide-keys` starts without them.

| Key | What it does |
|---|---|
| `↑` / `↓` (or `k` / `j`) | select another proposal; the table scrolls with the selection, so proposals below the screen come into view |
| `PgUp` / `PgDn` | move a page at a time |
| `Home` / `End` | jump to the first / last proposal |
| `Enter` | open the selected proposal; `Enter` again returns to the list |
| `p` / `n` | the voters of the selected proposal by voting address / the active nodes that have not voted on it (see [Voters](#voters)); there `←` / `→` take another proposal |
| `Space` | switch the latest votes under the table between all proposals and the selected one; its votes then follow `↑` / `↓` |
| `Esc` | back to the list; there it clears the filter, then the sort and the selection |
| `Tab` (`Shift-Tab` back) | move the keys to the changes seen this session, then to the latest votes, then back to the table; in the changes `↑` / `↓`, `PgUp` / `PgDn` and `Home` / `End` scroll and `Enter` or `Space` opens the list on the whole screen; in the latest votes they move a cursor and `Enter` opens the vote under it in full (see [Vote details](#vote-details)); `Esc` goes back |
| `c` / `v` | open the changes seen this session / the latest votes on the whole screen; the same key again returns (`Tab` there goes through the four lists) |
| `b` / `B` | the recent blocks / the superblocks on the whole screen (see [Blocks and superblocks](#blocks-and-superblocks)) |
| `←` / `→` | in the proposal table and in the votes and blocks on the whole screen: choose a column |
| `s` / `r` | there: sort by the chosen column (again: reverse) / reverse the order; without a chosen column `s` takes the next one; a click on a column title sorts as well |
| `=` | there: only the rows with the value under the cursor in the chosen column; the same again takes it back |
| `g` / `G` | in the recent blocks and the superblocks, also on the page of one: the older / newer block of the same pool, among those listed; elsewhere the same as `Home` / `End` |
| `/` | there: type a filter (see [Sort and filter](#sort-and-filter) and [the proposals](#sort-and-filter-the-proposals)) |
| `a` | clear the alerts (see [Alerts](#alerts)) |
| `h` (`?`) | hide or show the lines with the keys |
| `f` | fire a show; `Esc` ends a running one |
| `q` (or `Ctrl-C`) | quit; `Ctrl-Z` puts the view aside and `fg` brings it back |
| mouse | a click selects a proposal, a double click opens it, a click in the details goes back to the list, the wheel moves the selection; over the changes or the latest votes the wheel scrolls that list, a click on its title opens it on the whole screen and a click there goes back, a click on a vote selects it and a double click opens it |

While govwatch listens to the mouse, hold `Shift` (on a Mac usually `Option` or `Fn`) to select
text in the terminal, or start it with `--no-mouse`.

The big digits, the trigger line ("INCLUDED" / "NOT included") and the purple marks follow
the selection. The `--highlight` proposal keeps its purple numbers, bar and trend while another
row is selected, and both get the biggest show when they pass the threshold.

### Proposal details

`Enter` shows everything the node knows about the selected proposal, updated live
like the table; `↑` / `↓` go to the next proposal without leaving the view:

![Details of a proposal](docs/screenshot-details.png)

![The letters fall, and the new view falls in from above](docs/demo-cascade.gif)

- how many evonode or masternode votes are missing to the threshold
- URL, amount, payment window and which payment comes next, submission time, payment address, hash
- its payments so far: how many were paid and missed and the sums, how many are still to come, and
  every superblock of a multi-month proposal with its date and `paid`, `missed` or `next` (see below)
- votes by node type and the share of enabled nodes that voted
- yes and no votes cast in the last hour up to the last 30 days, the pace per day, the best day,
  and a forecast for the next trigger cutoff (see [Forecast](#forecast-and-vote-history))
- from how many voting addresses the yes votes come, how much the largest one holds, and how much
  weight voted elsewhere lately but not here
- the absY history since the proposal was submitted, with the threshold line
- its latest votes

A payment counts as `paid` when the coinbase of that superblock has an output with the address and
the amount of the proposal, and as `missed` when it has none. `unclear` means that several listed
proposals ask for the same amount to the same address and there are fewer such outputs. A missed
payment is not made up later: each superblock decides for itself. Dates with `~` are estimates.

The history, the pace and the `absY` line of the periods count every vote that govwatch knows, also those that were
replaced by a newer one or [lost](#changes-and-latest-votes); `dropped` is what these did to absY. Without a
history file it knows only the current votes and what it saw since the start: when a node votes
again, the node keeps only its newest vote, so the earlier one disappears from the past as well.

### Voters

One owner can run many nodes, so single nodes say little about who carries a proposal. `p` groups
its votes by the voting address of the nodes, the greatest first, with a Pareto chart: the share of
each address and the sum up to it, how many addresses make 80%, and what absY would be without the
largest one. An owner may use a separate address for every node, so the real groups can be larger.

`n` lists the enabled nodes that voted on another listed proposal in the last 45 days but not on
this one, also by address: their weight, the last vote, and how many yes and no votes they cast.
The yellow lines at the top would be enough to reach the threshold if all of them voted yes.

### Forecast and vote history

Most votes come in the last days before a trigger cutoff, so the pace of a quiet week says nothing.
The forecast looks at how absY of other proposals moved from this many days before a past cutoff to
the cutoff. Proposals that wait for their first cutoff are compared with new ones, the others with
those carried over from an earlier cycle. It shows the middle 60% of the outcomes and how many of
those moves would end above the threshold. With fewer than five comparable proposals there is none.
It is a range from few cycles, not a promise.

A node keeps only the newest vote of each masternode on a proposal, and nothing of proposals that
are gone. A history file keeps them, so that the forecast gets better with every cycle:

```sh
python3 govwatch.py --record      # scan once, add the new votes to ~/.local/share/govwatch/votes.jsonl
```

Run it from a timer, for example every 15 minutes in a crontab. When the file exists, the view reads
it and adds to it too. The timer also notes the votes that get lost while no view is open. `--history FILE` takes another file, `--history off` none. It holds only public
votes, voting addresses and losses; without it the forecast uses the last cutoff alone.

### Changes and latest votes

Under the table, `CHANGES SEEN THIS SESSION` lists what moved since the start (or since the last
superblock): votes per proposal, threshold crossings, new and removed proposals and triggers, and
masternodes and evonodes that change state:

- `RETURNED from a PoSe ban`: a banned node is enabled again
- `PoSe-BANNED`: an enabled node is banned
- `new on the list` / `left the list`: a node registered, or its collateral was spent

Each line names the nodes (collateral outpoint), how many proposals each has votes on, and the
enabled count after the change. The enabled count sets the funding threshold, so a threshold
change usually comes with one of these lines. Dash Core keeps counting the votes of a banned
node; the votes of a node that left the list are dropped.

- `VOTES LOST`: votes that no longer count although nobody voted again, with the node, the reason and
  the outcomes. Dash Core drops the votes of a node that `left the list` (its collateral was spent) and
  those of a node that `changed its voting key`. So a No count can fall without a new vote.

With a [history file](#forecast-and-vote-history) the list starts with what changed since the screen was
last open: `SINCE THE LAST RUN`, then the votes, thresholds, proposals and nodes that differ, and the lost
votes at the time they were noticed. The view keeps what it shows in `votes.jsonl.last` for that.

`LATEST VOTES` lists every current vote, newest first, and between them a `RETURN` line for each
node back from a PoSe ban (at the time govwatch saw it, with its weight and how many proposals it
has votes on), and a `LOST` line for each vote that no longer counts, with its outcome and the reason. Every line names the voter, the start of its collateral outpoint. Both lists scroll (`Tab`, the wheel) and open on the whole screen (`c`, `v`, or a
click on the title), where the votes can be sorted and filtered. `Space` limits the votes under the table to the
selected proposal; `v` then opens the whole screen with a filter for it. A scrolled list holds its place while new lines come in; `Home` goes back to the newest.

### Sort and filter

On the whole screen (`v`) the latest votes have column titles. `←` and `→` choose a column, `s` sorts by it and
`s` again (or `r`) reverses the order; a click on a title sorts too. Equal ones stay newest first.

`=` keeps only the votes with the value under the cursor in the chosen column: everything from this
voter, on this proposal or of this day. It adds up over the columns, and `=` again takes it back.

`/` filters while you type. A vote must match every word:

- `yes`, `no`, `abstain`, `return`, `lost`: the vote (`no` never matches a part of a name)
- `evonode` (`evo`, `x4`), `masternode` (`mn`, `x1`): the node type
- anything else: a part of the date (`12-24`), the voter or the proposal (its name or hash)
- `voter:0bbf` looks into one column only, `vote=no` for its whole value, `time>12-20` and `<` compare; with a chosen column `/`
  starts with its name

For example `no evo orchard` leaves the No votes of evonodes on proposals with "orchard" in the name.
`Enter` keeps the filter, `Esc` clears it. Sort and filter stay when you leave the list and come back;
the list under the table always shows every vote, newest first.

### Alerts

A line at the top and the sound of the terminal tell when something needs a look:

- the `--highlight` proposal loses votes, passes the threshold or falls below it (the threshold moves
  too), no longer fits the budget, or enters or leaves the leading trigger
- the cutoff is 7 days, 3 days, 24 hours, 6 hours or 1 hour away, or the trigger window opens

The line stays until `a` clears it. `--no-bell` turns the sound off, `--demo-alert` raises a test
alert at start. The sound comes from your terminal, also over ssh; some terminals have it switched off.

### Sort and filter the proposals

The same keys work in the proposal table: `←` / `→` choose a column, `s` sorts by it, `r` reverses,
`=` keeps only the rows with the value under the cursor, `/` types a filter, and a click on a title
sorts too. A word looks into the name, hash, status, address and url. A column takes a value:
`absy>300`, `no<50`, `dash>100`, `status:short`. The `#` stays the rank by absY. The details and the
pages of the voters go through the rows in the order shown. `Esc` clears the filter, then the sort.

![The proposals that are short of votes, by the DASH they ask for](docs/screenshot-filter.png)

### Blocks and superblocks

`b` lists the recent blocks: height, time, gap to the block before, gap to the block before of the
same pool (`-` when the list has none), pool, transactions, size, fees, ChainLock and the text in
the coinbase. Filtered by a pool, the line above the columns tells how often that pool finds a
block. `B` lists the last 36 superblocks: how many payments, the DASH paid, the budget, the share
used and what was left, and the pool that mined them. The line under the title sums up what is
listed: the share of each pool, the usual gap, or the money paid. Blocks mined by c2pool are purple,
and so is its name in every view. A miner that leaves no text in the coinbase goes by the start and
end of its payout address.

![The last superblocks](docs/screenshot-superblocks.png)

Both sort and filter like the votes. The columns take numbers too: `gap>10` and `pool-gap>60`
(minutes), `txs>50`, `size>20` (kB), `pool:viabtc`, `used<90`, `time>2026`. `Enter` opens a block:

- hash, difficulty, ChainLock and size
- its payouts: what the coinbase pays to the miner, the masternode, the Platform credit pool and, at a
  superblock, to each proposal, by name while it is still listed; in a p2pool or c2pool block also the
  P2Pool donation and the share chain reference, which pays nothing
- its transactions: txid, kind (payment, CoinJoin mixing, quorum commitment, Platform deposit or
  withdrawal, node registration or update), bytes, inputs, outputs, DASH out, fee and InstantSend

`PgUp` / `PgDn`, `Home` / `End` and the wheel scroll there, `↑` / `↓` go to the next block.

The blocks are read when a list is opened the first time, newest first (`--blocks N`, default 576,
about a day). After that only new ones are asked for.

### Vote details

In the latest votes (under the table after `Tab`, or on the whole screen after `v`) a cursor marks
one line; `Enter` opens it in full, `↑` / `↓` go to the next vote without leaving, and
`Enter`, `Esc` or a click go back to the list:

- the vote: when it was signed and when govwatch first saw it, outcome, weight and vote hash
- its proposal: absY against the threshold, status, weighted counts, amount, hash
- the node: collateral, proTxHash, type, status now (and its PoSe penalty), last payment, payee and
  voting address, from `masternode list json` (read again every 10 minutes)
- all current votes of that node, newest first, with the opened one marked

A `RETURN` line opens the same page for the node that came back from a PoSe ban, a `LOST` line for the
vote that was dropped, with the reason. The proposal details sum up the lost votes that were not cast again.

## Real-time updates (ZMQ)

By default (`--zmq auto`) govwatch asks the node which ZMQ feeds it publishes
(`getzmqnotifications`) and subscribes to the block and governance topics among
them. Each notification triggers a refresh within about 2 s; a vote or object
notification also rescans the votes, so the 1h/6h columns and the latest-votes
list follow at once. Polling with `dash-cli` keeps running as the fallback, and
the footer shows which feeds are live.

To publish the governance feeds, add to `dash.conf` and restart dashd:

```ini
zmqpubhashblock=tcp://127.0.0.1:28332
zmqpubhashgovernancevote=tcp://127.0.0.1:28332
zmqpubhashgovernanceobject=tcp://127.0.0.1:28332
```

`--zmq off` turns it off; `--zmq tcp://HOST:PORT` subscribes to an address
directly. The ZMQ client (ZMTP 3.0, NULL security, subscribe only) is part of
the script, so `pyzmq` is not needed.

| Column | Meaning |
|---|---|
| `NEW` before a name | the proposal was submitted in the last 7 days (`--new-days D` changes that, `0` turns the marks off); the header and the "more above / below" line count the new ones, also those off the screen |
| `absY` | yes minus no, weighted (an evonode vote counts 4); this is what funds |
| `run` | change of absY since the script started; the start time is shown as `run since` in the header |
| `poll` | change of absY since the previous refresh |
| `pays` | payment `k` of `n`: the one that falls on the next superblock, counted in real superblocks (`·` = a single payment) |
| `1h y/n`, `6h y/n` | weighted yes / no votes cast in the last 1 h / 6 h (scanned every 5 min, and right after a vote) |
| `status` | `FUND` above the threshold and fits the budget · `nobudget` above the threshold, budget used up · `short N` N more absY needed · `later` payment window starts after the next superblock · `ended` window ended before it · `IN-TRIG` / `not-in-T` named / not named in the leading superblock trigger |
| bar | absY against the funding threshold (the `┃` mark) |
| `48h Δ trend` | absY change over the last 48 h and its shape, with the votes that were replaced or lost (see [Proposal details](#proposal-details)) |

How the status is computed follows Dash Core: the threshold is one tenth of the
weighted count of enabled masternodes (evonodes weigh 4); proposals at or above
it are filled into the superblock budget in order of absolute yes (at a tie, the
greater hash first); a proposal takes part when the next superblock, estimated
with 2.62 minutes a block, falls into its payment window give or take 2 hours;
only triggers for the next superblock count. The trigger
cutoff is the superblock height minus the maturity window (1,662 blocks on
mainnet). Block-time estimates use the average of the last 48 and 576 blocks.

## Video stream (YouTube Live)

`govstream.py` keeps one `govwatch.py --frames` process running, draws every
frame into a 1920×1080 video with ffmpeg (one `drawtext` layer per colour) and
sends it to an RTMP ingest. Needs ffmpeg with `libx264` and the `drawtext`
filter, and a monospaced font (DejaVu Sans Mono by default).

```sh
python3 govstream.py preview                 # one PNG frame, path printed at the end
python3 govstream.py file test.flv           # local test recording, no network
python3 govstream.py youtube --url rtmp://a.rtmp.youtube.com/live2
```

Use the **Stream URL** shown in YouTube Studio for `--url`. Keep the stream key
out of the command line and out of chats: store it in a file only you can read.

```sh
mkdir -p ~/.config/govstream
read -rs K && printf %s "$K" > ~/.config/govstream/key && chmod 600 ~/.config/govstream/key
```

To run govwatch on another machine (the one with the Dash node) over ssh, and
to pass options to govwatch after `--`:

```sh
python3 govstream.py youtube --ssh user@node --ssh-opts "-i ~/.ssh/id_ed25519" -- --highlight fef74843
```

With `--ssh`, `govwatch.py` must be in the remote home directory (or set
`--remote-cmd`). The remote process ends when the stream stops.

### Music

The stream plays every track in `~/.config/govstream/music` in a loop (or the file or
folder given with `--music`; `--music-volume` sets the level). Formats can be mixed:
tracker modules (`.xm`, `.s3m`, `.mod`, `.it`), `.ogg`, `.mp3`, `.wav` and `.flac`. A file
that can't be played is skipped, and tracks added while the stream runs join at the next
round. With nothing in the folder the stream is silent.

`chiptune.py` writes twelve looping 8-bit tunes, free to use (MIT):

```sh
python3 chiptune.py ~/.config/govstream/music/                     # all of them
python3 chiptune.py ~/.config/govstream/music/march.wav liberty-bell   # one
```

| Tune | What it is |
|---|---|
| `govwatch-theme` | the keygen-style theme |
| `liberty-bell` | *The Liberty Bell* by John Philip Sousa (1893, public domain), in our 8-bit arrangement |
| `mountain-king` | *In the Hall of the Mountain King* by Edvard Grieg (1875, public domain): slow, then ever faster |
| `mountain-king-machine` | the same piece as an industrial machine: growling bass, crushed drums, a slow build, twice as long |
| `toccata` | *Toccata and Fugue in D minor*, BWV 565, by Johann Sebastian Bach (public domain), with a machine beat: the opening and the fugue's first entries |
| `gnossienne` | *Gnossienne No. 1* by Erik Satie (1890, public domain), as a slow industrial piece |
| `four-seasons` | *The Four Seasons* by Antonio Vivaldi (1725, public domain): the opening of Spring and Autumn, the storm from Summer, Winter and its Largo |
| `four-seasons-machine` | the same as an industrial machine, with a longer Winter |
| `silent-corridor` | a night patrol: low pulse, long shadows |
| `moonlit-rampart` | a gothic chase along the castle wall |
| `ember-wings` | a firebird over old temples: Japanese scale, then the climb |
| `zero-sector` | full speed through the last sector |

The notes of the five classics were checked against the open scores of the Mutopia Project and
other public sources; the arrangements are ours. The other tunes are original compositions in the
sound of 1980s home computers and consoles; none of them quotes a game.

### Background

Start in the background and stop:

```sh
nohup python3 govstream.py youtube > govstream.log 2>&1 & echo $! > govstream.pid
kill "$(cat govstream.pid)"
```

`--fps` and `--bitrate` change the video, `--work-dir` the folder for its text layers (default `/dev/shm/govstream`).
At the defaults (10 fps, 2500k cap) the stream uses about 1.6 Mbit/s upload,
roughly 0.7 of a CPU core and 260 MB of memory.

## Questions and ideas

Ask and discuss in the [thread on the Dash forum](https://www.dash.org/forum/threads/dash-govwatch-live-dash-governance-in-your-terminal-open-source-read-only.69664/).
Bugs can also go to the [issues](https://github.com/frstrtr/dash-govwatch/issues).

## Contributing

Open a pull request against `main`. A check (`.github/workflows/attribution.yml`) reads its commits,
title and description, and the commits that land on `main`. It fails on:

- attribution lines: co-author, "assisted by" or session trailers, "generated with" lines, a robot emoji
- an author or committer e-mail that is not a GitHub noreply address, or any other e-mail address in the text

Run it on your branch before you push:

```sh
python3 .github/check_attribution.py origin/main..HEAD
```

The tests need neither a node nor a network. They run against a made-up node (`tests/fakenode.py`), with
Python 3.8, 3.12 and the newest one on GitHub (`.github/workflows/tests.yml`), in about half a minute:

```sh
python3 -m unittest discover -s tests
```

## License

MIT, see [LICENSE](LICENSE).
