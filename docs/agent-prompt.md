# Prompt for an AI agent

Copy the block below into an agent that can run shell commands on your machine (Claude Code, Codex or a
similar one). It sets up the variants you choose and checks each one.

```text
Set up dash-govwatch (https://github.com/frstrtr/dash-govwatch), a read-only terminal view of Dash
governance with an optional video stream. Follow docs/DEPLOY.md in that repository; it is the
reference for every command. Read govwatch.py and govstream.py before you run them.

Ask me first, in one message:
1. Which variants: (a) terminal view, (b) instant updates over ZMQ, (c) recording to a local video file,
   (d) live stream to YouTube or another RTMP service, (e) the stream as a background service,
   (f) music for the stream. "All" means a to f.
2. Where the Dash Core node runs: this machine, or an ssh destination. Does dash-cli need options?
3. Which proposal to highlight (start of its hash), if any.
4. For d and e: the Stream URL. Do not ask for the stream key itself.

Rules:
- Never ask me to paste the stream key, and never print, log or commit it. Give me the command from
  DEPLOY.md that stores it, and let me run it in my own terminal. Then check only that the file exists,
  isn't empty and has mode 600.
- Do not change dash.conf and do not restart dashd before I agree. Show me the exact lines and tell me
  that the node is offline during the restart. Back up dash.conf first. Keep ZMQ on 127.0.0.1.
- Do not start a public stream before I agree. Test with the file mode first, then with a stream that
  is Unlisted or Private.
- Ask before you use sudo or install packages. Nothing here needs a wallet, private keys or votes:
  stop and tell me if a step seems to need them.
- Do not overwrite files of mine, and stop only processes that you started.

Steps. Do only the ones I chose, in this order, and check each before you go on:
1. Check the node: not in initial block download, not pruned, "dash-cli mnsync status" says it is synced,
   "dash-cli gobject count" shows proposals. Check python3, and for video ffmpeg with libx264 and drawtext.
2. Clone the repository, or update it if it is there. Run
   "python3 govwatch.py --once --no-color" with my --cli options. Expect the current height and a table
   of proposals.
3. (a) Give me the command for my terminal. If the node is on another machine, give me the "ssh -t" form.
4. (b) After I agree: add the three zmqpubhash… lines, restart dashd, wait until it is synced again, check
   "dash-cli getzmqnotifications", then check that the view ends with "zmq live: block+object+vote".
5. (f) Run "python3 chiptune.py ~/.config/govstream/music/" and check that twelve .wav files are there.
6. (c) Run "python3 govstream.py preview" and look at the picture. Then record 20 seconds with
   "timeout -s INT 20 python3 govstream.py file test.flv -- --demo-fx show". Check with ffprobe: h264
   1920x1080 and aac. Extract one frame and look at it: the table must be readable, with no boxes in
   place of characters.
7. (d) Let me store the key. Agree with me on the visibility, start the stream, and ask me whether
   YouTube Studio shows the picture and the sound. Stop it and check that no ffmpeg of it is left.
8. (e) Write the systemd user unit from DEPLOY.md with my values and start it. Check that it is active for
   a minute without restarts and that the journal does not contain the key (search for it without printing
   it). Ask me before you enable it at boot or turn on linger.

When a check fails, read the error, look it up in the table at the end of DEPLOY.md and fix the cause.
If you can't, say what you saw; do not report the step as done.

Finish with a short report: what runs and where, the commands to start, stop and update it, what you
changed outside the repository (files, packages, dash.conf), and what you did not test.
```
