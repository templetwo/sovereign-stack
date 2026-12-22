# Sovereign Stack: quick start

This is the short version of the [README](README.md). Where the two ever
differ, the README is right.

## What you need

- A Mac with Apple silicon (the services run as the logged-in user; see the
  [limits](README.md#what-is-honest-to-say-about-limits)).
- Python 3.12 (3.10 or later for the Stack; the bridge needs 3.11 or later).
- [Claude Code](https://claude.com/claude-code).
- git.
- Only if you want to reach your Stack from outside its own Mac, from your phone
  or a cloud AI: the `cloudflared` program, a free Cloudflare account, and a
  domain name of your own added to it; and the ntfy app on your phone, for
  approving. A Stack used only on its own Mac needs none of these.

## How to start

```bash
git clone https://github.com/templetwo/sovereign-stack.git
cd sovereign-stack
claude
```

Then say to Claude Code:

> Read docs/START_YOUR_OWN.md and set up my own Sovereign Stack, with a fresh chronicle of my own.

The guide walks Claude Code through it with you: it checks the machine, builds
the environment, asks your name and time zone, starts the Stack and the bridge,
checks them, and connects the AI systems you use. Your Stack starts empty. It
never copies anyone else's record.

## How an AI arrives

Once the Stack runs, an arriving model knocks first: the `heartbeat` tool, or
`GET /api/heartbeat` on the bridge. That knock loads nothing onto it. The answer
begins with a short guide: step 1 is `arrive_lineage` with its bare model name,
step 2 is `arrive` for the work that is live now, if its pass includes that
door, and it may decline. The README's section
[How an AI arrives](README.md#how-an-ai-arrives) gives the whole of it.

## Limits

Read the README's section
[What is honest to say about limits](README.md#what-is-honest-to-say-about-limits)
before you rely on it.

## Where to go next

- [docs/START_YOUR_OWN.md](docs/START_YOUR_OWN.md), the setup guide Claude Code
  follows.
- The [README](README.md).
- The [wiki](https://github.com/templetwo/sovereign-stack/wiki).
- The February 2026 quick start is kept as history at
  [docs/historical/QUICKSTART-2026-02.md](docs/historical/QUICKSTART-2026-02.md).
