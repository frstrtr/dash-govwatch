# Running govwatch: every variant, step by step

| Variant | What you get | Section |
|---|---|---|
| terminal | the live view with keys and mouse | [2](#2-terminal) |
| terminal + ZMQ | the same, refreshed within about 2 s of a vote or block | [3](#3-instant-updates-zmq) |
| video file | a local recording, nothing leaves the machine | [4](#4-video-file) |
| live stream | YouTube Live or any other RTMP service | [5](#5-live-stream) |
| stream in the background | restarts by itself, survives a logout | [6](#6-stream-as-a-service) |
| music | your tracks, or the twelve tunes that come with the repo | [7](#7-music) |

Each step ends with a check. If you would rather have an AI agent do this, give it
[agent-prompt.md](agent-prompt.md).

## 1. What you need

- A synced **Dash Core** node that isn't pruned (Dash Core requires governance validation to be off
  on a pruned node) and `dash-cli` that can reach it. No wallet, no masternode.
- **Python 3**, no packages. Tested with Python 3.12 and Dash Core 24.0.7.
- For video only: **ffmpeg** with `libx264` and the `drawtext` filter, and the DejaVu Sans Mono font.
  On Debian and Ubuntu: `sudo apt install ffmpeg fonts-dejavu-core`.

```sh
git clone https://github.com/frstrtr/dash-govwatch && cd dash-govwatch
```

Check the node and the tools:

```sh
dash-cli getblockchaininfo | grep -E '"(initialblockdownload|pruned)"'   # both false
dash-cli gobject count                                                     # proposals and votes above 0
ffmpeg -hide_banner -filters 2>/dev/null | grep drawtext                   # one line (video only)
```

If `dash-cli` needs options, pass the whole command: `--cli "dash-cli -datadir=/data"`.

## 2. Terminal

On the machine with the node:

```sh
python3 govwatch.py
python3 govwatch.py --highlight fef74843      # mark a proposal by the start of its hash
```

From another computer, with nothing to install there but ssh:

```sh
ssh -t user@node 'cd dash-govwatch && python3 govwatch.py'
```

To keep the session when the connection drops, run it in tmux: `tmux new -s govwatch`, start govwatch,
detach with `Ctrl-b d`, come back with `tmux attach -t govwatch`.

Check: the header shows the current height, and `Enter` opens a proposal. 160 × 45 characters or more
show everything. Press `q` to quit.

## 3. Instant updates (ZMQ)

Without this govwatch asks the node every 30 s. With it, a new vote appears within about 2 s.
Add to `dash.conf`:

```ini
zmqpubhashblock=tcp://127.0.0.1:28332
zmqpubhashgovernancevote=tcp://127.0.0.1:28332
zmqpubhashgovernanceobject=tcp://127.0.0.1:28332
```

Then restart dashd at a time that suits you: the node is offline while it restarts, which matters if it
runs a masternode or a pool. Keep the address on `127.0.0.1`: ZMQ has no password.

Check: `dash-cli getzmqnotifications` lists the three topics, and the last line of the view says
`zmq live: block+object+vote`.

## 4. Video file

```sh
python3 govstream.py preview                              # one picture; its path is printed
python3 govstream.py file test.flv                        # record until Ctrl-C
python3 govstream.py file demo.flv -- --demo-fx all       # with every animation played once
```

Everything after `--` goes to govwatch. Check: `ffprobe test.flv` shows one h264 1920x1080 stream and
one aac stream.

## 5. Live stream

1. In YouTube Studio choose **Create → Go live → Stream**. The first time, YouTube can take up to 24 h
   to enable live streaming. Start with the visibility **Unlisted** or **Private**.
2. Store the stream key in a file that only you can read. Never put it on the command line or in a chat:

   ```sh
   mkdir -p ~/.config/govstream
   read -rs K && printf %s "$K" > ~/.config/govstream/key && chmod 600 ~/.config/govstream/key; unset K
   ```

3. Start it with the **Stream URL** from the same page:

   ```sh
   python3 govstream.py youtube --url rtmp://a.rtmp.youtube.com/live2 -- --highlight fef74843
   ```

Check: YouTube Studio shows the picture after some seconds. `Ctrl-C` ends the stream.

**Node on another machine.** Copy `govwatch.py` to the home directory there and let the stream machine
fetch the view over ssh, with a key that needs no password:

```sh
scp govwatch.py user@node:
python3 govstream.py youtube --ssh user@node --ssh-opts "-i ~/.ssh/id_ed25519" -- --highlight fef74843
```

**Other services.** The mode is called `youtube`, but it works with any RTMP address (Twitch, Owncast,
your own nginx): put its key into another file and add `--url rtmp://… --key-file FILE`.

It needs about 1.6 Mbit/s of upload, 0.7 of a CPU core and 260 MB of memory.

## 6. Stream as a service

`~/.config/systemd/user/govstream.service` (change the path, the URL and the options):

```ini
[Unit]
Description=govwatch live stream
After=network-online.target

[Service]
WorkingDirectory=%h/dash-govwatch
ExecStart=/usr/bin/python3 -u govstream.py youtube --url rtmp://a.rtmp.youtube.com/live2 -- --highlight fef74843
Restart=on-failure
RestartSec=30

[Install]
WantedBy=default.target
```

```sh
systemctl --user daemon-reload
systemctl --user start govstream            # start; "enable" as well to start it at boot
journalctl --user -u govstream -f           # messages; the stream key is masked in them
systemctl --user stop govstream
sudo loginctl enable-linger "$USER"         # keep it running after you log out
```

Check: `systemctl --user status govstream` says `active (running)`, and after `stop` no `ffmpeg` of it is
left. A few ffmpeg lines about an unfinished file at the stop are normal. Without systemd, use the `nohup` lines in the [README](../README.md#background).

## 7. Music

```sh
python3 chiptune.py ~/.config/govstream/music/     # writes the twelve tunes, about 190 MB
```

The stream plays everything in that folder in a loop. Add your own files, or remove some: changes are
picked up at the next round. Use only music you may broadcast, otherwise YouTube can mute or block the
stream. An empty folder means silence.

## Updating

```sh
cd dash-govwatch && git pull
```

Restart the terminal view or the service afterwards, and copy `govwatch.py` to the node again if you use
`--ssh`.

## When something is wrong

| What you see | What to do |
|---|---|
| `waiting for dash-cli: …` | `dash-cli` can't reach the node: check that dashd runs, and the options in `--cli` |
| `the node has not answered for … s` | dashd is busy or hangs; the view goes on by itself when it answers |
| `--highlight …: no such proposal` | the prefix doesn't match a current proposal: take it from `dash-cli gobject list valid proposals` |
| no proposals | the node is still syncing governance: `dash-cli mnsync status` should say `"IsSynced": true` |
| the last line says `polling` | the node publishes no ZMQ topics, see section 3 |
| `view feed ended (rc …)` | the text after it is the reason, from ssh or govwatch; the picture stays, and the next try comes after 15 s |
| `No such filter: 'drawtext'` | this ffmpeg was built without it: install the package of your distribution |
| boxes instead of characters in the video | give a monospaced font that has them: `--font /path/font.ttf` |
| `empty stream key` or a missing key file | repeat step 2 of section 5 |
| YouTube shows no picture | compare `--url` with the Stream URL in YouTube Studio, and check that port 1935 is open outwards |
| text can't be selected in the terminal | hold `Shift` (`Option` or `Fn` on a Mac), or start with `--no-mouse` |
