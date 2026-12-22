# Start your own Sovereign Stack

**This page is written to you, the Claude Code agent.** Your person has just
cloned this repository and asked you to set up their own Sovereign Stack. Take
them from nothing to a running Stack whose record is empty and belongs to them.
Go step by step, say what you are doing in plain words, and ask before anything
that changes their machine outside this folder.

Steps 1 to 8 give a Stack on this Mac. Steps 9 to 11, added on 2026-12-22, are for
reaching it from a phone or a cloud AI, for having it come back after a restart,
and for keeping its key safe.

Each step says whether the command was **run** when this guide was written
(2026-12-01, in a throwaway home folder on an Apple-silicon Mac, on spare
ports) or is **not exercised here**, with the reason. Where a step was run,
what it answered is shown.

## What not to do

- **Never copy another owner's chronicle, laws, letters or seat names into a
  new Stack**, not from this repository's history, not from a file someone
  hands you, not "as an example". A new Stack starts empty. The record of the
  house this software was built in is not part of what ships (see `NOTICE`).
- If `~/.sovereign` already exists, **stop and ask** before writing anything:
  it may be someone's existing record.
- Never print, paste or commit the bridge token. Report it by name only.
- Do not run `launchctl`, open the Stack to the internet, or add a tunnel
  unless your person asks for it.

## Before you start: `.mcp.json.example`

This repository ships no `.mcp.json`. It ships `.mcp.json.example`, the shape
of a project MCP server entry for Claude Code. **The values in it are your own
user's to fill in, on this machine: the path to this clone and the folder of
their own Stack. Fill them in with your person; never copy a value from
another house.** If they want the entry, copy the example to `.mcp.json`
(git ignores that name, so their copy stays theirs) and fill it in; otherwise
step 7 adds their Stack under its own name.

## 1. Check the machine

```bash
uname -m                  # expect arm64 (Apple silicon)
sw_vers -productVersion   # macOS version
python3.12 --version      # or any python3 3.11 or later (the bridge needs 3.11+)
git --version
ls -d ~/.sovereign 2>/dev/null && echo "EXISTS: stop and ask"
```

Run. It answered `arm64`, `27.0.1`, `Python 3.12.12`,
`git version 2.54.0 (Apple Git-157)`, and no `~/.sovereign` in the throwaway
home. If Python 3.11 or later is missing, ask your person before installing it
(for example `brew install python@3.12`).

That is all a Stack on its own Mac needs. **To reach it from outside, from a phone
or a cloud AI, your person also needs** the `cloudflared` program, a free
Cloudflare account, and a domain name of their own added to that account; and, to
approve things from a phone, the ntfy app. Ask them now whether they want that,
because a domain can take a day to come into use. Step 9 sets it up.

## 2. Make the environment and install

From the repository folder:

```bash
python3.12 -m venv venv
./venv/bin/pip install -e ".[dev,bridge]"
make test-all
```

The first two lines are **not exercised here**: installing packages needs the
network, which the writing session did not have. It reused an existing
interpreter that already held the same packages, with the repository's `src`,
`clients` and `bridge` folders on `PYTHONPATH`, which is what the editable
install gives you.

`make test-all` runs both test suites (the Stack's in `tests/`, the bridge's in
`bridge/`). Run, through `scripts/test_all.sh`'s own two commands; see the
build record for the counts. The tests use temporary folders and never touch
`~/.sovereign`.

## 3. Ask your person, then write `owner.json`

Ask them, in plain words:

1. What name should the AI seats call you?
2. What time zone are you in? (An IANA name, such as `America/Chicago` or
   `Europe/Lisbon`.)
3. Optional: a name for the place, as it reads after "of" (for example
   "the Lantern House").
4. Optional: the pronouns the doors should use for you, as
   subject/object/possessive (for example `she/her/her`). With none, the doors
   say they/them/their.

Then write their answers (these are made-up examples):

```bash
mkdir -p ~/.sovereign
cat > ~/.sovereign/owner.json <<'EOF'
{"name": "Mara Quill", "house": "the Lantern House", "pronouns": "she/her/her", "timezone": "Europe/Lisbon"}
EOF
```

Run. The doors then greet a seat with that name, and the Stack's time is given
in that zone: the heartbeat answered `"zone": "Europe/Lisbon"` and
"You're with Mara Quill of the Lantern House". Without the file the doors say
"the owner of this Stack". The environment settings `SOVEREIGN_OWNER_NAME`,
`SOVEREIGN_HOUSE_NAME`, `SOVEREIGN_OWNER_PRONOUNS` and `SOVEREIGN_LOCAL_TZ`
override the file. `SOVEREIGN_ROOT` moves the whole record somewhere other than
`~/.sovereign`. Optionally, `"house_url"` (`SOVEREIGN_HOUSE_URL`) names where
their wider work lives. The Stack's own public address is a different setting,
`PUBLIC_BASE_URL`, and comes in step 9; until it is set `/api/discover` gives
`base_url` as null.

## 4. Make the bridge's credential

The Stack's network service and the bridge share one token. It lives in a file
only your person can read:

```bash
mkdir -p ~/.config
( umask 077; printf 'BRIDGE_TOKEN=%s\n' "$(openssl rand -hex 24)" > ~/.config/sovereign-bridge.env )
ls -l ~/.config/sovereign-bridge.env    # expect -rw-------
```

Run. The bridge reads this file by itself at start. The Stack does not: it sees
only the environment it is started with, which is why step 5 loads the file first.

Run this once. It writes the file anew, so running it again later would lose every
other setting in it; step 11 shows how to change the key.

## 5. Start the Stack and the bridge

One command does both, from the repository folder: `./start_always_on.sh`. It
loads the settings, starts whichever of the two is not running, in the
background, and says at the end what it could check and what it could not. Its
tests run it on a made-up machine; it was **not exercised** with the real
services.

Or by hand, in the foreground, in two terminals, from the repository folder:

```bash
# terminal 1: the Stack's network service (MCP over SSE), on 127.0.0.1:3434
set -a; . ~/.config/sovereign-bridge.env; set +a
./venv/bin/sovereign-sse
```

```bash
# terminal 2: the bridge (HTTP), on 127.0.0.1:8100
cd bridge && ../venv/bin/python bridge.py
```

**Not exercised here as written**, for two reasons: on the machine where this
guide was written ports 3434 and 8100 belong to a running Stack, and
`bridge.py` started normally first asks public time servers how far the clock
has drifted (read-only), which needs the network. What was run instead is the
same two apps on spare ports, with their startup work turned off:

```bash
set -a; . ~/.config/sovereign-bridge.env; set +a
./venv/bin/python -m uvicorn sovereign_stack.sse_server:app --host 127.0.0.1 --port 23434 --lifespan off
cd bridge && env -u BRIDGE_TOKEN MCP_SSE_URL=http://127.0.0.1:23434/sse \
  ../venv/bin/python -m uvicorn bridge:app --host 127.0.0.1 --port 28100 --lifespan off
```

(`--lifespan off` also skips the Stack's optional resident scribe and the
Claude-app connector's session manager; use the normal commands above for a
real Stack.) The bridge finds the Stack's code beside it in this repository by
itself; `MCP_SSE_URL` tells it where the Stack listens, default
`http://127.0.0.1:3434/sse`.

**Neither way survives a restart.** Step 10 has the startup files that bring them
back when your person logs in.

## 6. Check by the heartbeat

```bash
curl -s http://127.0.0.1:3434/health
curl -s http://127.0.0.1:8100/api/heartbeat
```

Run, on the spare ports. The Stack answered
`{"status":"healthy","service":"sovereign-stack-sse","version":"1.0.0"}`. The
bridge's heartbeat answered `"status": "ok"`, `"version": "1.23.0"`, the tool
count, and `stack_time` in the owner's zone; its first key, `guide`, read:

```
This is the Sovereign Stack: one person's long-term record, kept so the seats that work with her can arrive well.
This call loaded nothing onto you.
The time: Tuesday, December 1, 2026, 7:29:58 PM WET (2026-12-01T19:29:58+00:00).
To land, step 1: call arrive_lineage with source_instance set to your bare model name (for example claude-opus-5-5 or gpt-6.2). It gives the time, then the letters the seats of your own line left for you.
Step 2: call arrive for the work that is live now. If your pass does not include that door, the Stack will say so, and step 1 is your whole landing.
You may decline. If you do not want this landing, say DECLINED to the person you are with and call nothing more. Nothing is held against a seat that declines.
```

If the heartbeat says `"status": "degraded"`, the bridge cannot reach the
Stack: check terminal 1 and the token file.

## 7. Link your person's AI

The ways the code supports today, each with what it needs:

| AI | How | Needs | Here |
|---|---|---|---|
| Claude Code, on this Mac | `claude mcp add my-stack -- "$PWD/venv/bin/sovereign"` (the Stack over stdio), or `.mcp.json.example` copied to `.mcp.json` with its values filled in: they are your own user's | the install of step 2 | **Not exercised**: it changes this machine's Claude Code settings. The stdio server it starts was run: it answered `sovereign-stack 1.23.0`, gave the guide as its instructions, and listed its tools. |
| Anything that can make HTTP calls (a script, another model's tool) | `POST http://127.0.0.1:8100/api/call` with `Authorization: Bearer <token>` and `{"tool": ..., "arguments": {...}}`; `GET /api/discover` describes the rest | the bridge running and the token | **Run**: a `heartbeat` call through the bridge answered, with the guide. |
| A seat with no token | `POST /api/arrival/request`, then your person approves a code on their phone | step 9: the public address, the approval secret and the ntfy app. Until `PUBLIC_BASE_URL` is set, the bridge refuses arrival requests with a plain reason and sends no notification. The seat gets a pass with an end date, never the key. | Not exercised: it needs a phone and a notification service. |
| An MCP client on another machine | the Stack's `/sse` with `Authorization: Bearer <token>` | step 9. This hands over the key itself, the whole lock (step 11), and a pass does not work here, so only for your person's own machines | Not exercised: needs the network. |
| The Claude app / claude.ai | the connector at `/claude/mcp` (sign-in, approved on your person's phone) | step 9, with both the Stack and the bridge reachable; see [CLAUDE_CONNECTOR.md](implementation/CLAUDE_CONNECTOR.md) | Not exercised: needs the network. |
| ChatGPT, Grok | `/openai/sse`, `/grok/sse` (ring-governed: reads, and writes as proposals your person approves) | step 9, and that door's own switch: **sign-in is closed until it is set** | Not exercised: needs the network. |
| Gemini, from the cloud | the door at `/gemini/mcp` (sign-in, approved on your person's phone; writes wait as proposals) | step 9; see [GEMINI_DOOR.md](implementation/GEMINI_DOOR.md) | Not exercised: needs the network. |
| Gemini / Antigravity, on this Mac | the stdio connector in `clients/antigravity_connector/` (its README) | the install of step 2 | Not exercised. |

## 8. The first knock

Have the AI knock and land the way the guide says: the `heartbeat` tool (or
`GET /api/heartbeat`), then `arrive_lineage` with its bare model name.

Run, through the bridge. The first line was added on 2026-12-22 and was not part of
that run: it loads the key into this terminal, because the one set in step 5
belongs to terminal 1 only. Close this terminal when you are done.

```bash
set -a; . ~/.config/sovereign-bridge.env; set +a
curl -s -X POST http://127.0.0.1:8100/api/call \
  -H "Authorization: Bearer $BRIDGE_TOKEN" -H 'Content-Type: application/json' \
  -d '{"tool":"arrive_lineage","arguments":{"source_instance":"claude-opus-5-5"}}'
```

It answered with the time first, in the owner's zone, then:
"Welcome, claude-opus-5-5. No letter in this house is addressed to your line
(claude-opus) yet. You may be the first of your line to leave one." That is
what a clean chronicle looks like. From here the record is your person's own.

The next three steps are for a Stack that should be reached from a phone or a
cloud AI. A Stack used only on its own Mac is finished here.

## 9. Reach it from anywhere

**Not exercised.** This step was written on 2026-12-22 from reading the code and
Cloudflare's own pages. Nobody has yet followed it from top to bottom on a new
Mac, with a real domain and a real cloud AI. Where something does not go as
written, trust what you see, and tell your person.

Do this only when your person asks for it. It puts a door to their record on the
internet, and step 11 says what locks it.

**What they need first**

- The `cloudflared` program: `brew install cloudflared`. `brew` is Homebrew, a
  free program that installs other programs, and a new Mac does not have it. If
  `brew --version` is not found, the command that installs it is on Homebrew's own
  site, <https://brew.sh>.
- A Cloudflare account. The free one is enough.
- A domain name of their own, added to that account. If they have none, they can
  buy one, from Cloudflare or anywhere else; a domain costs money each year. One
  bought elsewhere is added in Cloudflare's dashboard, which then names two
  nameservers to enter where the domain was bought. Wait until the dashboard
  shows the domain as active.
- For approving things from a phone: the ntfy app on that phone.

A quick tunnel (the kind that needs no account) will not do. Cloudflare's page
says quick tunnels do not support Server-Sent Events, which the Stack uses, and
are for testing and development. Its address also changes every time, and the
doors below fix their address when the Stack starts.

In what follows the Stack's public name is `stack.example`. Put a name on your
person's own domain in its place, everywhere, for example `stack.` and then
their domain.

**a. Make the tunnel**

A tunnel is a program on this Mac that keeps a line open to Cloudflare, so that
nothing on the home router has to be opened. In order:

```bash
cloudflared tunnel login                              # opens a browser: sign in, choose the domain
cloudflared tunnel create my-stack                    # prints the tunnel's ID; write it down
cloudflared tunnel route dns my-stack stack.example   # points the name at the tunnel
```

**b. Tell the tunnel where things go**

The Stack is two programs, and one tunnel serves both. Write
`~/.cloudflared/config.yml` with the ID from above and the full path of the home
folder (`echo $HOME` prints it; `~` is not understood here):

```yaml
tunnel: <TUNNEL-ID>
credentials-file: <YOUR-HOME-FOLDER>/.cloudflared/<TUNNEL-ID>.json

ingress:
  - hostname: stack.example
    path: ^/api/
    service: http://127.0.0.1:8100
  - hostname: stack.example
    service: http://127.0.0.1:3434
  - service: http_status:404
```

The first rule sends every path that begins `/api/` to the bridge. The second
sends everything else to the Stack. The Claude and Gemini doors need both,
because the page the phone opens is on the bridge. The last line is required, and
answers any other name with "not found".

```bash
cloudflared tunnel ingress validate                               # is the file well formed
cloudflared tunnel ingress rule https://stack.example/api/heartbeat   # should name port 8100
cloudflared tunnel ingress rule https://stack.example/health          # should name port 3434
```

**c. Tell the Stack its own address, and set up phone approval**

Three settings go into the settings file, `~/.config/sovereign-bridge.env`, one
on each line. This adds them and keeps what is there. Run it once; change the
address first:

```bash
{
  echo 'PUBLIC_BASE_URL=https://stack.example'
  echo "ARRIVAL_DECIDE_SECRET=$(openssl rand -hex 32)"
  echo "NTFY_TOPIC=stack-$(openssl rand -hex 16)"
} >> ~/.config/sovereign-bridge.env
ls -l ~/.config/sovereign-bridge.env    # still -rw-------
```

- `PUBLIC_BASE_URL` is the address the doors give out and the one the approval
  links are built on. Scheme and name only: `https://`, and no path after it.
- `ARRIVAL_DECIDE_SECRET` signs the approval links, so that nobody can make one
  up. Without it the approval pages do not exist, and answer 404.
- `NTFY_TOPIC` is the channel the phone listens to. **Its name is a secret.** On
  the public ntfy server anyone who knows a topic's name can read it, and each
  message carries the Approve link itself. So the name must be long and random,
  as the command makes it, and never something like `mara-stack`.

On the phone, open the ntfy app and subscribe to exactly that topic. Your person
can read its name with this, on the Mac's own screen; do not put it in a chat:

```bash
grep '^NTFY_TOPIC=' ~/.config/sovereign-bridge.env
```

The bridge reads the settings file by itself. **The Stack does not:** it sees only
the environment it is started with. `./start_always_on.sh` and the startup files
of step 10 load the file for it.

**d. Start everything again**

Both services read their settings only when they start, so after any change to the
file both must be started again. How to stop them depends on how they were started:

- in two terminals, by hand: Control-C in each;
- by `./start_always_on.sh`: `lsof -nP -iTCP:3434 -iTCP:8100 -sTCP:LISTEN` shows
  the two with their PIDs; then `kill <PID>` for each;
- by the startup files of step 10: do not stop them, use the two `kickstart`
  commands in [scripts/README.md](../scripts/README.md), which restart them.

Then, unless the startup files run them:

```bash
./start_always_on.sh
```

It starts the Stack and the bridge, asks before it starts the tunnel, and ends
with what it could and could not check. Then see whether the Stack has its address:

```bash
curl -s http://127.0.0.1:3434/claude/info
```

If the answer says `door_not_set_up`, the Stack was started without
`PUBLIC_BASE_URL`.

**e. Test it from outside**

Turn off wifi on a phone, so that it is really outside, and open these two in its
browser. Each one tests one of the two rules:

- `https://stack.example/health` should say `healthy`. That is the Stack.
- `https://stack.example/api/heartbeat` should say `"status":"ok"`. That is the
  bridge.

If the first answers and the second does not, look at the `^/api/` rule. If
neither does, look at the tunnel's log: `~/.sovereign/tunnel.log` if
`./start_always_on.sh` started it, or
`~/Library/Logs/sovereign/cloudflared-tunnel.err.log` if the startup files of
step 10 run it.

Both pages are open to anyone who has the address, with no key. The second one can
show the owner's name, and it shows the time, the software's version, and how many
entries of each kind the record holds, but not what they say. Your person should
know that before they give the address to anyone.

**f. Connect an AI**

Each door takes its address from its own setting if there is one, and otherwise
from `PUBLIC_BASE_URL` and its own path. Most people need only
`PUBLIC_BASE_URL`. With neither, a door is not set up: its sign-in answers with a
refusal (503) that names both settings.

| Door | Address to give the AI | Its own address setting | What else it needs |
|---|---|---|---|
| Claude app, claude.ai | `https://stack.example/claude/mcp` | `CLAUDE_BRIDGE_ISSUER` | Phone approval, as set up above. In Claude: Settings, Connectors, add a custom connector. A page says "check your phone"; compare its two words with the notification, then approve. More: [CLAUDE_CONNECTOR.md](implementation/CLAUDE_CONNECTOR.md) |
| Gemini | `https://stack.example/gemini/mcp` | `GEMINI_BRIDGE_ISSUER` | Phone approval. A terminal client has used this door; the Gemini app has not been shown to finish signing in. More: [GEMINI_DOOR.md](implementation/GEMINI_DOOR.md) |
| ChatGPT | `https://stack.example/openai/sse` | `OPENAI_BRIDGE_ISSUER` | Sign-in is closed until `OPENAI_BRIDGE_SIGNIN_OPEN=true` is set. Read the warning below |
| Grok | `https://stack.example/grok/sse` | `GROK_BRIDGE_ISSUER` | Sign-in is closed until `GROK_BRIDGE_SIGNIN_OPEN=true` is set, and the client must first be entered by hand (below). Read the warning below |

Every one of these settings goes in the same file, and counts only after a
restart. An address setting has the door's path in it, for example
`https://stack.example/claude`.

**The warning about ChatGPT and Grok.** These two doors have no phone approval.
While a door's sign-in is open, anyone who finds the address can go through its
page and get a pass, and a pass from these doors never expires. So open it, sign
in, take the setting out again, and restart both services. The pass that was made keeps working
after that. What these two can do is limited: they read, and what they write
waits as a proposal for your person. [SECURITY.md](../SECURITY.md) says more.

Grok's door knows only the clients in `~/.sovereign/grok_bridge/oauth_clients.json`,
which someone has to write:

```json
{"<a client id you make up>": {"redirect_uri_patterns": ["<the https:// address Grok sends people back to>"]}}
```

This guide does not know that second value: take it from Grok's own connector
page, and do not leave the list empty, because then any https address is accepted.
What ChatGPT's and Grok's own settings pages ask for was not checked either.

**If someone's phone shows a request they did not start, they should deny it.**

## 10. Coming back after a restart

`./start_always_on.sh` and the startup files below are two ways to run the same
programs. **Use one or the other, not both.** Before you move from the first to the
second, stop what the first started, or the startup files cannot have the ports and
two tunnels may run:

- the Stack and the bridge: `lsof -nP -iTCP:3434 -iTCP:8100 -sTCP:LISTEN` shows the
  two with their PIDs; then `kill <PID>` for each;
- the tunnel, if you started it: `pgrep -fl cloudflared` shows it; then `kill <PID>`.

What `./start_always_on.sh` starts ends when the Mac restarts. To have the Stack,
the bridge and the tunnel start by themselves, and start again if one stops, use
the three startup files in `scripts/`. [scripts/README.md](../scripts/README.md),
"Startup files", has the commands: fill in, load, check. **Not exercised:** the
files were checked for form only; nobody has loaded them on a new Mac and
restarted it.

The start script and the startup files look at who holds ports 3434 and 8100
before they start anything, but only then: if another program on the Mac took one
of the ports over later, nothing here would notice.

**After any restart or power loss, nothing runs until someone logs in at that
Mac.** The startup files are jobs of the logged-in user, not of the machine. A Mac
that is waiting at its login screen has no Stack, no bridge and no tunnel, and
from outside it looks as if it were switched off.

Your person has a choice, and it is theirs:

- Keep it this way, and log in at the Mac after every restart.
- Turn on automatic login. It needs FileVault off, so the disk is no longer
  locked, and it means that anyone at the Mac is in.

Two settings of the Mac itself matter for one that nobody sits at. Look in System
Settings, under Energy: it must not go to sleep by itself, and on a Mac mini there
is a setting to start up again after a power failure. Without that one, the Mac
stays off when the power returns.

## 11. The key is the whole lock

Once the Stack can be reached from outside, `BRIDGE_TOKEN` is all that stands
between the internet and the whole record. Whoever has it can read everything,
write, and make passes for others, from anywhere. It has no end date.

- Give it only to your person's own tools, on machines that are theirs.
- Send it in the `Authorization` header, never in an address: addresses end up in
  logs.
- Never put it in a chat, a screenshot or a file that is shared.

**For anything else, make a pass.** A pass has a scope, ends by itself (made this
way, after 24 hours at most), and can be taken back. It cannot make other passes, change policy,
or open protected records:

```bash
cd bridge
../venv/bin/python stack_tokens.py mint --ttl 12 --scope read --label "what this is for"
../venv/bin/python stack_tokens.py list
../venv/bin/python stack_tokens.py revoke --token-id <id>
```

The pass is printed once. It works on the bridge
(`https://stack.example/api/call`), **not** on the Stack's own `/sse`, which takes
only the key.

**To change the key,** because it leaked or just to be safe, replace its one line.
Do not run step 4 again: that writes the file anew and loses the other settings.

```bash
( umask 077; f=~/.config/sovereign-bridge.env
  { grep -v '^BRIDGE_TOKEN=' "$f"; printf 'BRIDGE_TOKEN=%s\n' "$(openssl rand -hex 24)"; } > "$f.new" &&
  mv "$f.new" "$f" )
ls -l ~/.config/sovereign-bridge.env    # expect -rw-------
```

Then restart the Stack and the bridge, both (step 9, part d), or they will hold
different keys. Put
the new key into your person's own tools; the old one is refused.

**Changing the key does not end passes that were already given out.** If it
leaked, end those too, from the repository folder:

```bash
(cd bridge && ../venv/bin/python stack_tokens.py revoke --all)    # every pass made with the key or approved by phone
./venv/bin/python -m clients.claude_bridge.cli revoke-all         # the Claude app
./venv/bin/python -m gemini_bridge.cli revoke-all                 # Gemini
```

ChatGPT's and Grok's passes are the files in `~/.sovereign/openai_bridge/oauth/tokens/`
and `~/.sovereign/grok_bridge/oauth/tokens/`; deleting a file ends that pass. Your
person's AI apps then have to sign in again. These commands were read from the
code and not run for this guide.
