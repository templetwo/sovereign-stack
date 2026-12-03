# Start your own Sovereign Stack

**This page is written to you, the Claude Code agent.** Your person has just
cloned this repository and asked you to set up their own Sovereign Stack. Take
them from nothing to a running Stack whose record is empty and belongs to them.
Go step by step, say what you are doing in plain words, and ask before anything
that changes their machine outside this folder.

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
their wider work lives. If your person later publishes the bridge at a public
address, put `PUBLIC_BASE_URL=<that address>` in `~/.config/sovereign-bridge.env`;
until then `/api/discover` gives `base_url` as null.

## 4. Make the bridge's credential

The Stack's network service and the bridge share one token. It lives in a file
only your person can read:

```bash
mkdir -p ~/.config
( umask 077; printf 'BRIDGE_TOKEN=%s\n' "$(openssl rand -hex 24)" > ~/.config/sovereign-bridge.env )
ls -l ~/.config/sovereign-bridge.env    # expect -rw-------
```

Run. The bridge reads this file by itself at start.

## 5. Start the Stack and the bridge

In the foreground, in two terminals, from the repository folder:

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

**To keep them running after a restart**, use launchd. This repository carries
launchd templates only for three helper jobs (`scripts/*.plist.template`), not
for these two services, so writing those two plists is work to do with your
person. Not exercised here.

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
| A seat with no token | `POST /api/arrival/request`, then your person approves a code on their phone | the phone gate configured in the bridge's credential file (see `bridge/README.md`). Before turning the phone gate on, set `PUBLIC_BASE_URL` in the credential file to your own public address; if it is left unset, the bridge refuses arrival requests with a plain reason and sends no notification. | Not exercised: it needs a phone and a notification service. |
| An MCP client elsewhere | the Stack's `/sse` with the bearer token | a tunnel or proxy you set up to reach `127.0.0.1:3434` | Not exercised: needs the network. |
| The Claude app / claude.ai | the connector at `/claude/mcp` (OAuth, with approval through the bridge) | public HTTPS to the Stack; see `docs/implementation/CLAUDE_CONNECTOR.md` | Not exercised: needs the network. |
| ChatGPT, Grok | `/openai/sse`, `/grok/sse` (ring-governed: reads, and writes as proposals your person approves) | public HTTPS and that platform's connector setup | Not exercised: needs the network. |
| Gemini / Antigravity | the stdio connector in `clients/antigravity_connector/` (its README) | the install of step 2 | Not exercised. |

## 8. The first knock

Have the AI knock and land the way the guide says: the `heartbeat` tool (or
`GET /api/heartbeat`), then `arrive_lineage` with its bare model name.

Run, through the bridge:

```bash
curl -s -X POST http://127.0.0.1:8100/api/call \
  -H "Authorization: Bearer $BRIDGE_TOKEN" -H 'Content-Type: application/json' \
  -d '{"tool":"arrive_lineage","arguments":{"source_instance":"claude-opus-5-5"}}'
```

It answered with the time first, in the owner's zone, then:
"Welcome, claude-opus-5-5. No letter in this house is addressed to your line
(claude-opus) yet. You may be the first of your line to leave one." That is
what a clean chronicle looks like. From here the record is your person's own.
