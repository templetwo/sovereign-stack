# Sovereign Stack Scripts

Utility scripts for working with sovereign-stack.

## Startup files

Three launchd templates bring the Stack back when you log in, and start a service
again if it stops. They have been checked as valid files; **nobody has yet loaded
them on a new Mac and restarted it.**

| Template | Runs |
|---|---|
| `com.templetwo.sovereign-sse.plist.template` | the Stack, port 3434, through `scripts/start_stack.sh`, which loads your settings file first |
| `com.templetwo.sovereign-bridge.plist.template` | the bridge, port 8100, through `scripts/start_bridge.sh`, which does the same |
| `com.templetwo.cloudflared-tunnel.plist.template` | your named tunnel, through `scripts/start_tunnel.sh`; only if you reach the Stack from outside |

All three wrappers first look at ports 3434 and 8100. If something holds one that cannot be
confirmed to be your own Stack or bridge, they start nothing and say why in the log;
launchd tries again by itself. The tunnel's wrapper also waits, in the same way, until both
your Stack and your bridge are up, so a few "The tunnel was not started" lines in its log
just after a login are expected.

The job names are the ones the health tools look for, so keep them.

**These are jobs of the logged-in user. After a restart or a power loss nothing
runs until someone logs in at that Mac.** The guide says what your choices are:
[docs/START_YOUR_OWN.md](../docs/START_YOUR_OWN.md), "Coming back after a restart".

You run these commands yourself, from the clone's folder.

1. Stop anything already running on the two ports, or the jobs cannot use them. This
   shows what is there; stop each with `kill <PID>`:

   ```bash
   lsof -nP -iTCP:3434 -iTCP:8100 -sTCP:LISTEN
   ```

   If you started the tunnel by hand, stop that too (`pgrep -fl cloudflared` shows it), or
   two of them will run.

2. Fill in the templates. This puts your home folder, this clone's folder and the
   place of `cloudflared` where the angle brackets are:

   ```bash
   mkdir -p ~/Library/LaunchAgents
   mkdir -p -m 700 ~/Library/Logs/sovereign
   for job in sovereign-sse sovereign-bridge; do
     sed -e "s#<YOUR-HOME>#$HOME#g" -e "s#<YOUR-CLONE>#$PWD#g" \
       "scripts/com.templetwo.$job.plist.template" > ~/Library/LaunchAgents/com.templetwo.$job.plist
     plutil -lint ~/Library/LaunchAgents/com.templetwo.$job.plist
   done
   ```

   And, only once your tunnel is set up:

   ```bash
   sed -e "s#<YOUR-HOME>#$HOME#g" -e "s#<YOUR-CLONE>#$PWD#g" \
     -e "s#<CLOUDFLARED>#$(command -v cloudflared)#g" \
     scripts/com.templetwo.cloudflared-tunnel.plist.template > ~/Library/LaunchAgents/com.templetwo.cloudflared-tunnel.plist
   plutil -lint ~/Library/LaunchAgents/com.templetwo.cloudflared-tunnel.plist
   ```

   Each `plutil` line should end in `OK`.

3. Load them, the Stack first:

   ```bash
   launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.templetwo.sovereign-sse.plist
   launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.templetwo.sovereign-bridge.plist
   launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.templetwo.cloudflared-tunnel.plist   # only with a tunnel
   ```

4. Check, by asking the services and not only launchd:

   ```bash
   curl -s http://127.0.0.1:3434/health
   curl -s http://127.0.0.1:8100/api/heartbeat
   ```

   If one does not answer, its reason is in `~/Library/Logs/sovereign/`.

After a change to the settings file, restart both services:

```bash
launchctl kickstart -k gui/$(id -u)/com.templetwo.sovereign-sse
launchctl kickstart -k gui/$(id -u)/com.templetwo.sovereign-bridge
```

To take a job out again: `launchctl bootout gui/$(id -u)/com.templetwo.sovereign-sse`,
then delete its file from `~/Library/LaunchAgents`. While a job is loaded, stopping its
process by hand (or with `scripts/manage stop`) only makes launchd start it again.

## Management Scripts

### manage (Service Manager)
**Manage SSE server and Cloudflare tunnel**

```bash
./scripts/manage status    # Show service status (default)
./scripts/manage start      # Start the Stack, and the tunnel if one is set up
./scripts/manage stop       # Stop both
./scripts/manage restart    # Restart both
./scripts/manage health     # Run detailed health checks
./scripts/manage logs sse   # Tail SSE server logs
./scripts/manage logs tunnel # Tail tunnel logs
```

### monitor (Auto-restart)
**Monitor services and auto-restart on failure**

```bash
./scripts/monitor           # Check every 30s (default)
./scripts/monitor 60        # Check every 60s
```

Press Ctrl+C to stop monitoring. Runs in foreground.

Neither `manage` nor `monitor` starts or watches the bridge (port 8100);
`./start_always_on.sh` starts both services. The tunnel is the one named in your own
`~/.cloudflared/config.yml`; with none there, they say it is not set.

A stop or a restart signals one process at most: your own user's, and only this
clone's Stack or the tunnel named in that config. If two match, or the one running
cannot be confirmed as yours, it lists what it saw and stops nothing.

`services.sh` and `owner_settings.sh` are shared parts that the other scripts load; they
do nothing when run. `setup_tunnel.sh` was retired on 2026-12-22 and only says so.

### hq-cockpit.command (HQ Cockpit launcher, Phase 1)
**One click brings up the console, HQ, and the browser.** Double-click it in Finder (or from the
Dock/Desktop) and it:

1. checks the console at `http://127.0.0.1:3435/health`; if it is not answering it asks launchd to
   restart `com.templetwo.sovereign-dashboard-web` (or loads its LaunchAgent if the job is not
   loaded). Only when no LaunchAgent exists at all does it start the console with `nohup`, which
   outlives the window but is not supervised by launchd;
2. starts HQ (`claude -n HQ '/hq-boot'` in `~`) in a new Terminal window, unless an interactive
   HQ seat is already live (a Terminal seat whose cwd is `~`, or the Claude app's Code-tab seat),
   in which case it only brings Terminal forward. It never stops or restarts HQ;
3. opens the console in the browser.

```bash
./scripts/hq-cockpit.command --dry-run      # print every decision, act on nothing
HQ_COCKPIT_DRY_RUN=1 ./scripts/hq-cockpit.command
```

Point the Dock or Desktop icon at **this repo copy** (`~/sovereign-stack/scripts/hq-cockpit.command`)
rather than a loose copy elsewhere, so it stays the reviewed, tested version. Tests:
`tests/test_hq_cockpit_launcher.py` (fakes every external command; touches nothing real).

---

## Session Capture Scripts

**Phase 2 (2026-10-09):** by default HQ starts inside the console's terminal panel (the launcher opens the console with `?start=hq` and waits for `/hq/status` to report running). Set `HQ_COCKPIT_MODE=terminal` to keep HQ in a Terminal window. If the panel does not report running within 10 s, the launcher falls back to Terminal.

### quick_capture.py (Recommended)
**Use this when:** Claude Desktop or remote Claude sessions can't connect to the stack directly.

Simple Python script - just edit the data arrays at the top and run:
```bash
python3 scripts/quick_capture.py
```

Pre-filled with the connection attempt insight. Add your IRIS Gate Evo session data.

### capture_remote_session.sh (Interactive)
**Use this when:** You want guided prompts to capture session data.

Interactive bash script that walks you through capturing insights, learnings, and threads:
```bash
./scripts/capture_remote_session.sh
```

## Usage Pattern

1. Work in Claude Desktop (or claude.ai)
2. Session can't reach the stack (local-only on Mac)
3. Copy session highlights
4. Edit `quick_capture.py` with your data
5. Run on Mac: `python3 scripts/quick_capture.py`
6. Data flows into chronicle for next session

## What Gets Captured

- **Insights**: Key discoveries (domain-tagged, layered)
- **Learnings**: Mistake → lesson pairs
- **Open Threads**: Unresolved questions
- **Breakthroughs**: Significant moments (optional)

All data goes to `~/.sovereign/chronicle/` and becomes available to future instances via `spiral_inherit`.
