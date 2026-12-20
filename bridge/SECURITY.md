# Security Policy

## Reporting a Vulnerability

Email **templetwo@proton.me** with a description of the issue, steps to reproduce,
affected version(s) or commit, and any relevant log output or proof-of-concept code.

Please do not file a public GitHub issue before a fix has been coordinated.
Public disclosure before a patch is available puts all users at risk. Encrypted
email is welcome; request a public key at the same address.

We follow coordinated disclosure. Reporters are credited in release notes unless
they prefer anonymity.

## Supported Versions

Since 2026-12-01 the bridge lives in this repository's `bridge/` folder and is
released with the Stack. The supported line is the Stack's: 2.1.x, as the root
`SECURITY.md` says. Security patches land on `main` first; a tagged release
follows when the maintainer cuts one. The hardening of 2026-12-18 is on `main` and
is not in a tagged release yet; the root page has a section on it.

The bridge carries no version of its own: its heartbeat reads `version` from
the checkout it serves and reports that checkout's commit as `source_commit`
and `bridge_commit`. **When you report an issue, cite that commit (or a commit
sha), not only the `version` field.**

## Scope

**In scope** — vulnerabilities in:

- `bridge.py` — every REST route, the auth check, the rate limiter, request
  validation, the idempotency cache, and the CORS/static-file configuration
- `session_tokens.py` — the scoped-token store, the scope map, and any path by
  which a scoped token reaches a capability its scope does not grant
- `arrival_gate.py` / `approval_gate.py` — the consent-gated arrival flow: signed
  decide URLs and their HMAC, the approve→consume transition, replay of a poll or
  a decide link, and the pending-request caps
- `stack_tokens.py` — the mint/revoke/list CLI
- `watchman/sanitizer.py`, `watchman/spool_writer.py`, `watchman/eyes_policy.json`
  — redaction and content-leak boundaries on anything the watchman ships outward
- `bridge_config.py` — credential loading
- the root route `GET /` — it must answer its one fixed line and read nothing from the
  request (the status page it once served was retired 2026-12-01)

**Out of scope** — issues in:

- Nothing else in this repository is out of scope, but it is covered by the
  root `SECURITY.md`, not this page: the `sovereign_stack` package, its tools,
  chronicle and governance circuits, and the doors under `clients/`. Reports
  go to the same address
- User-managed infrastructure: Cloudflare Tunnel configuration, reverse proxies,
  launchd plist deployment, and similar operational concerns
- The operator's own secret management — file modes on
  `~/.config/sovereign-bridge.env`, where bearer tokens are pasted, and the like
- ntfy.sh itself, or the delivery reliability of push notifications
- Third-party dependencies, unless this repo's usage is what makes them
  exploitable — report those upstream
- Vulnerabilities in Claude Desktop, Claude Code, or any Anthropic product

If you are unsure whether something is in scope, report it anyway and we will triage it.

## Response Timeline

| Stage                            | Target                     |
|----------------------------------|----------------------------|
| Initial acknowledgment           | Within 72 hours of receipt |
| Triage and severity assessment   | Within 5 business days     |
| Status update or coordinated fix | Within 14 days (confirmed) |
| CVE assignment                   | For CVSS >= 7.0 severity   |

These are targets, not guarantees. This is a single-maintainer project; complex
issues may require more time, and delays will be communicated. If you receive no
acknowledgment within 72 hours, follow up at the same address.

## Known Boundaries

The following are by design, and are noted here so they are not reported as
vulnerabilities — and so operators know what they are accepting.

**The bridge binds to localhost only.** `bridge.py` runs on `127.0.0.1:8100`.
Every deployment that reaches it from outside the machine does so through an
operator-supplied tunnel or reverse proxy. Exposing the port on a public
interface without one is an operator error, not a defect here.

**Two credentials, deliberately unequal.** The master token (`BRIDGE_TOKEN`, read
from `~/.config/sovereign-bridge.env`) is full access; mode `600` on that file is
strongly recommended, and it is never logged. Since 2026-12-18 no part of any
credential the bridge refuses is logged either: the log line carries the scheme
word and the length only. Scoped session tokens (`svs_`
prefix) are least-privilege and revocable: at no scope may one mint or revoke
tokens, set policy, or reach the protected drawer. Since 2026-12-18 the
protected-records checks that ran for a local seat run on every scoped token
as well, before the call and on the answer, and refuse when they cannot be
sure. Since 2026-12-19, on the seat and pass paths, the answer to a read the
code classes as producing text is also searched for the note kept beside each
protected record (its stakes), which is removed from it as the record's own
text is; reads that return structure are covered by the entry filter, as
before. If a note cannot be loaded or verified, text reads on those two paths
are refused until it is repaired, and the refusal names at most a short prefix
of the note's archive id and the reason, never the note's text. The archive
index is read again on each such read. The root page says what those checks
do, where text matching stops, and what the seat and pass paths still do not
do (a last look at the finished text, which the four doors have while they
hold protected records back).
Session tokens are stored as
sha256 only — plaintext exists in exactly one poll response and nowhere else,
which also means **a lost session token cannot be recovered, only revoked and
reminted.**

**The arrival gate fails closed.** With `ARRIVAL_DECIDE_SECRET` unset, every
`/api/arrival/*` route returns 404 rather than running unauthenticated. This is
intended: a missing signing key must disable the door, not open it.

**`PUBLIC_BASE_URL` is security-relevant configuration.** It is the origin signed
into the approve/deny links pushed to a phone. It has no default (since
2026-12-01; before then it defaulted to the maintainer's own host): with it
unset, the arrival request and the connector's approval request are refused (503,
`failure_class` `no_public_address`) and no link is built or pushed.

**`/api/arrival/request` is unauthenticated by design.** That is the whole point
of the door: a tokenless seat must be able to knock. It is bounded by caps
rather than by auth. Since 2026-12-18 they are, each with its figure and the
basis for it written beside it in `arrival_gate.py` and `bridge.py`:

- how many requests one address may have waiting at once, and a backstop on
  how many requests from outside the machine may wait in total;
- how many requests one address may make in an hour, whatever label it gives;
- how many phone notifications an hour requests from outside may cause, over
  this door and the connector's approval door together, with a share per
  address;
- the length of each text field, and the size of a request body that comes
  from outside with no valid credential.

A caller who reaches a cap gets 429 with the count (422 for a field that is
too long, 413 for a body that is too large). A
request that starts on the machine itself is counted per address only, never
against the outside totals, so a flood from outside cannot lock out the
owner's own seats. The hourly notification limit is shared among callers from
outside, who can use it up for one another until the hour passes; its count is
kept in memory and starts again when the bridge restarts. Report a way to
*bypass* a cap; the absence of auth on that route is not itself the bug.

**CORS is `allow_origins=["*"]`.** The bridge is meant to be called from arbitrary
web seats, and it authenticates with an `Authorization` header rather than
cookies, so a hostile page cannot ride an ambient session. A hostile page in an
operator's browser can still reach unauthenticated routes on localhost. Such a
request counts as coming from the machine itself, so the per-address caps
above are what bound it.

**The root address reads nothing from the request.** Until 2026-12-01 `GET /` served a
status page that took its token from the query string (`?token=`), which put the token
in browser history and in intermediaries' logs. That page is retired: `/` now answers one
fixed line of text pointing at `/api/discover`, and a token put in its address is neither
used nor echoed. A link that still carries one leaks it to whatever logs the request, so
send a token only in the `Authorization` header.

**No interactive documentation routes.** Since 2026-12-18 `/docs`, `/redoc` and
`/openapi.json` are off. `/api/discover` and `/api/tools` describe the surface.

**An unexpected fault says little.** Since 2026-12-18 a fault the bridge did not
expect answers with a fixed sentence and a short reference. The detail is in
the bridge's own log under that reference, and nowhere in the answer.

**Local data is plaintext.** Session-token metadata, arrival requests, and the
watchman spool live under `~/.sovereign/` unencrypted. Ensure the directory is not
world-readable (`chmod 700 ~/.sovereign`).
