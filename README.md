# dash-govwatch

Live terminal view of Dash governance: every current proposal with its absolute
yes votes against the funding threshold, the budget fill for the next
superblock, a countdown to the superblock trigger cutoff, and the latest
masternode / evonode votes.

![govwatch](docs/screenshot.png)

[![A block mined by c2pool: the snake eats c2pool, then the view comes back with fireworks](docs/demo-c2pool.gif)](docs/demo.mp4)

▶ [Full demo video, 40 s with music](docs/demo.mp4): every animation in turn, recorded from the stream renderer on a live mainnet node.
The events in the demo are replayed, not real, and so are the miner tags (`--demo-miner`).

- **Read-only.** It only runs `dash-cli` queries (`getblockcount`, `getblockhash`,
  `getblockheader`, `getblock`, `getrawtransaction`, `getgovernanceinfo`, `getzmqnotifications`,
  `gobject count / list / getcurrentvotes`) and listens to the node's ZMQ
  notifications when they are set up. It never votes and never writes to the node.
- **Real time.** With ZMQ, a new block, vote or governance object refreshes the
  view within about 2 s; `dash-cli` polling every 30 s stays as the fallback.
- **No dependencies.** Python 3 standard library only (tested with Python 3.12
  and Dash Core 24.0.7).
- **Optional video stream.** `govstream.py` renders the same view in colour and
  sends it to YouTube Live (or any RTMP ingest) with ffmpeg.

## Terminal view

Run it where `dash-cli` can reach a synced Dash Core node:

```sh
python3 govwatch.py                                    # live view, refresh every 30 s, Ctrl-C quits
python3 govwatch.py --highlight fef74843               # mark one proposal (hash prefix)
python3 govwatch.py --cli "dash-cli -datadir=/data"    # custom dash-cli command
python3 govwatch.py --once --no-color                  # print one plain frame and exit
python3 govwatch.py --csv gov.csv                      # also append every refresh to a CSV file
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

| No vote | Superblock |
|---|---|
| ![pac-man on a No vote](docs/demo-novote.gif) | ![superblock](docs/screenshot-superblock.png) |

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

| Key | What it does |
|---|---|
| `↑` / `↓` (or `k` / `j`) | select another proposal; the table scrolls with the selection, so proposals below the screen come into view |
| `PgUp` / `PgDn` | move a page at a time |
| `Home` / `End` | jump to the first / last proposal |
| `Esc` | back to the `--highlight` proposal and the top of the table |
| `f` | fire a show |

The big digits, the trigger line ("INCLUDED" / "NOT included") and the purple marks follow
the selection. The `--highlight` proposal keeps its purple numbers, bar and trend while another
row is selected, and both get the biggest show when they pass the threshold.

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
| `absY` | yes minus no, weighted (an evonode vote counts 4); this is what funds |
| `run` | change of absY since the script started; the start time is shown as `run since` in the header |
| `poll` | change of absY since the previous refresh |
| `1h y/n`, `6h y/n` | weighted yes / no votes cast in the last 1 h / 6 h (scanned every 5 min) |
| `status` | `FUND` above the threshold and fits the budget · `nobudget` above the threshold, budget used up · `short N` N more absY needed · `later` payment window starts after the next superblock · `ended` window ended before it · `IN-TRIG` / `not-in-T` named / not named in the leading superblock trigger |
| bar | absY against the funding threshold (the `┃` mark) |
| `48h Δ trend` | absY change over the last 48 h and its shape, rebuilt from the times of the current votes |

How the status is computed follows Dash Core: the threshold is one tenth of the
weighted count of enabled masternodes (evonodes weigh 4); proposals at or above
it are filled into the superblock budget in order of absolute yes; the trigger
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

At the defaults (10 fps, 2500k cap) the stream uses about 1.6 Mbit/s upload,
roughly 0.7 of a CPU core and 260 MB of memory.

## License

MIT, see [LICENSE](LICENSE).
