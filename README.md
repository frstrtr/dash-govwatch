# dash-govwatch

Live terminal view of Dash governance: every current proposal with its absolute
yes votes against the funding threshold, the budget fill for the next
superblock, a countdown to the superblock trigger cutoff, and the latest
masternode / evonode votes.

![govwatch](docs/screenshot.png)

- **Read-only.** It only runs `dash-cli` queries (`getblockcount`, `getblockhash`,
  `getblockheader`, `getgovernanceinfo`, `gobject count / list / getcurrentvotes`).
  It never votes and never writes to the node.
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

| Column | Meaning |
|---|---|
| `absY` | yes minus no, weighted (an evonode vote counts 4); this is what funds |
| `run` | change of absY since the script started |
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

Start in the background and stop:

```sh
nohup python3 govstream.py youtube > govstream.log 2>&1 & echo $! > govstream.pid
kill "$(cat govstream.pid)"
```

At the defaults (10 fps, 2500k cap) the stream uses about 1.6 Mbit/s upload,
roughly 0.7 of a CPU core and 260 MB of memory.

## License

MIT, see [LICENSE](LICENSE).
