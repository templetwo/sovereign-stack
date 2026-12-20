# Security Policy

## Reporting a Vulnerability

Email **templetwo@proton.me** with a description of the issue, steps to reproduce,
affected version(s), and any relevant log output or proof-of-concept code.

Please do not file a public GitHub issue before a fix has been coordinated.
Public disclosure before a patch is available puts all users at risk. Encrypted
email is welcome; request a public key at the same address.

We follow coordinated disclosure. Reporters are credited in the changelog unless
they prefer anonymity.

## Supported Versions

| Version | Supported       |
|---------|-----------------|
| 2.1.x   | Yes (current)   |
| 2.0.x   | No              |
| < 2.0   | No              |

Only the 2.1 line receives security patches. A patch lands on `main` first; a
tagged release follows when the maintainer cuts one. Users on older versions
should upgrade before reporting issues.

The hardening of 2026-12-18, described in its own section below, is on `main` and
is not in a tagged release yet. Until it is, run `main` to have it.

## Scope

**In scope** — vulnerabilities in:

- The `sovereign_stack` Python package (`src/sovereign_stack/`)
- CLI entry points (`sovereign`, `sovereign-sse`, and related tools)
- Daemon code (`nape_daemon.py`, modules under `src/sovereign_stack/daemons/`)
- The dispatcher and tool registration layer
- The MCP server transport (stdio and SSE modes)
- Guardian code (`guardian_tools.py`). Its tools were retired on 2026-09-06
  and a call to one is refused; a way to make one run is in scope
- Chronicle read/write paths and governance circuits
- The bridge in `bridge/`. It has its own page, `bridge/SECURITY.md`, with its
  own scope and boundaries; reports go to the same address
- The doors for outside models under `clients/` (Claude, ChatGPT, Grok,
  Gemini, LM Studio) and the shared code they stand on (`clients/bridge_core/`)

**Out of scope** — issues in:

- Third-party MCP servers used alongside this package
  (`@modelcontextprotocol/server-filesystem`, `@modelcontextprotocol/server-memory`)
  — report those to their respective maintainers
- User-managed infrastructure: Cloudflare Tunnel configuration, launchd plist
  deployment, reverse proxies, and similar operational concerns
- The user's bearer token storage or local secrets management practices
- Vulnerabilities in Claude Desktop, Claude Code, or any Anthropic product

If you are unsure whether something is in scope, report it anyway and we will triage it.

## Response Timeline

| Stage                                          | Target                        |
|------------------------------------------------|-------------------------------|
| Initial acknowledgment                         | Within 72 hours of receipt    |
| Triage and severity assessment                 | Within 5 business days        |
| Status update or coordinated fix               | Within 14 days (confirmed)    |
| CVE assignment                                 | For CVSS >= 7.0 severity      |

These are targets, not guarantees. Complex issues may require more time.
We will communicate delays promptly. If you receive no acknowledgment within
72 hours, follow up at the same address.

## Known Boundaries

The following behaviors are by design and noted here to prevent confusion with
security vulnerabilities:

**Bridge bearer token.** The master token (`BRIDGE_TOKEN`) gives full access to
the bridge and to the SSE server's own endpoint. Both read it from the process
environment; in the reference deployment that environment is filled from
`~/.config/sovereign-bridge.env`, and mode `600` on that file is strongly
recommended. The token is never written to the chronicle or to an audit trail.
Since the hardening of 2026-12-18 the bridge writes no part of a credential it
refuses to its log (only the scheme word and the length), and the SSE server
masks the value of a `token=` query in its access log. A credential sent in an
address can still be recorded by a tunnel or proxy in front of the server, so
send it in the `Authorization` header. If the token is exposed, rotate it at
once and restart both servers.

**Retired tools are refused.** The guardian tools (`guardian_quarantine` among
them) were retired on 2026-09-06. A call to a retired tool is refused and names
its replacement where one exists.

**The Claude connector does not hold protected records back.** Unlike the
four doors named in the section on the hardening below, it returns a protected
record as the Stack delivers it.

**Local-only mode.** In stdio mode (the default Claude Desktop configuration) the
server is not network-accessible and the attack surface is limited to local
processes. The SSE server binds to `127.0.0.1:3434` by default and its own
endpoint, `/sse`, refuses a caller that does not present the master token. With
no token configured it refuses everyone, unless `SSE_ALLOW_UNAUTHENTICATED` is
set to `true`; do not set that on a machine a tunnel or proxy can reach. Do not
bind the server to a public interface without a reverse proxy or tunnel in
front of it.

**Data directory.** `~/.sovereign/` stores memory, governance audit trails, and
session handoffs in plaintext JSON. No encryption at rest is applied by this
package. Ensure the directory is not world-readable (`chmod 700 ~/.sovereign`).

## The hardening of 2026-12-18

A review of the doors that face outside the owner's machine found places where
the code did less than this page and the bridge's page said. This work closes
them. It is on `main`. An owner who runs `main` restarts both servers to have
it. Nothing has to be moved by hand: the arrival store gains one column, added
automatically, and the sign-in folders and files of the ChatGPT and Grok doors
are set to owner-only modes as they are next used. An owner who uses the
ChatGPT or Grok door will see three changes after the restart, each described
below: new sign-ins there are refused until the owner opens them, protected
records are no longer returned there, and every read there ends with one line
saying how many protected items were held back. In that default position a
result that is not plain text is returned as JSON text.

### What it closes

- **Protected records on a scoped pass.** A scoped session pass now gets the
  same protected-records checks a local seat gets. A call that addresses a
  protected record is refused, a protected record is dropped whole from the
  answer with everything attached to it, and the body of a protected record
  is removed from text the Stack renders. If the list of protected records
  cannot be read, the call is refused. Before this work these checks ran for a
  local seat only. The owner's own credential reads the owner's own records,
  as before. The next item covers the note kept beside a protected record;
  what the text checks on this path still do not do is named below.
- **The note kept beside a protected record, on the bridge's own two paths (a
  follow-up of 2026-12-19).** A protected record has a body and a note the
  owner keeps beside it (its stakes). On a local seat and on a scoped pass, a
  read the code classes as producing text now searches its answer for that
  note as well as for the body, and removes it from the rendered text, from
  the error string and from a replayed answer. Reads that return structure
  are covered by the entry filter, as before: an entry that carries its
  stakes is dropped whole. It fails closed: if a note cannot be loaded or
  verified, or is too short to search for, every text read on those two paths
  is refused before it is sent to the Stack, until the note is repaired. Such
  a refusal names at most the first twelve characters of the note's archive
  id and the reason, never the note's text. The archive index is read again on
  each such read, so a new designation takes effect at once. The owner's own
  credential reads as before.
- **Protected records at the ChatGPT and Grok doors.** Both doors now hold
  protected records back by default, by the same steps the Gemini and LM
  Studio doors use, and refuse the whole read when they cannot be sure. While
  a door holds them back, every read there ends with one line saying how many
  protected items were held back, zero included, and a result that is not
  plain text is returned as JSON text.
- **Sign-in at the ChatGPT and Grok doors is closed by default, in the code.**
  While closed, the sign-in and registration routes answer 404, create
  nothing and write nothing, and no stored code is turned into a pass. A pass
  that already exists keeps working.
- **`spiral_inherit` is no longer offered at those two doors.** It saves a new
  session state over the Stack's own, which is a write, not a read.
- **Limits at the doors that ask the owner.** A request for a pass, and a
  sign-in started at a connector's door, each send a notification to the
  owner's phone, and both can be started from outside with no credential.
  They are now bounded per
  requesting address and, for requests from outside the machine, in total:
  how many may wait at once, how many may be made in an hour, how many
  notifications an hour may be caused from outside, how long each text field
  may be, and how large a request body with no valid credential may be. A
  caller who reaches a limit is told which one, with the count. Requests that
  start on the owner's machine are not counted against the outside limits.
  The sign-in routes of the ChatGPT and Grok doors gained limits of their own
  on body size, on pending sign-ins and, at the ChatGPT door, on registered
  clients.
- **Fault answers.** An unexpected fault in the bridge now answers with a
  fixed sentence and a reference. The detail stays in the server's log.
- **Credentials in logs.** As described under Known Boundaries above.
- **The bridge's interactive documentation routes are off** (`/docs`,
  `/redoc`, `/openapi.json`). `/api/discover` and `/api/tools` still describe
  the surface.
- **The identity gate** compares its static credential in constant time.
- **The seat header** (`X-Sovereign-Seat`) is honoured only from a caller on
  the same machine. A request that was forwarded for a client somewhere else
  cannot name a seat.

### Settings an owner now has

Each is an environment variable of the server process and takes effect when
the server is started with it. Only the exact value shown changes the default;
unset, empty, or any other spelling is the default.

| Setting | Default | Changes when set to |
|---------|---------|---------------------|
| `OPENAI_BRIDGE_SIGNIN_OPEN` | sign-in closed at the ChatGPT door | `true` |
| `GROK_BRIDGE_SIGNIN_OPEN` | sign-in closed at the Grok door | `true` |
| `OPENAI_DOOR_PROTECTED_RECORDS`, `GROK_DOOR_PROTECTED_RECORDS` | protected records held back at that door | `whole-with-stakes` |

One door's setting does not change the other door.

### What it does not close

- **Opened sign-in at the ChatGPT and Grok doors is not an owner approval.**
  When an owner opens sign-in at one of these doors, an approval proves that
  the consent page was shown in the same browser. It does not prove that the
  owner approved: these two doors have no confirmation on the owner's phone,
  as the Claude and Gemini doors have. Leave the switch closed except while
  you are signing in yourself, and close it again after.
- **Passes from those two doors do not expire.** A pass issued by the ChatGPT
  or Grok door stays valid until its stored record is removed.
- **Protected text is found by matching.** An entry designated protected is
  dropped whole wherever it appears as an entry. Where its text has been
  copied into something else, it is found by matching the text, and matching
  has limits: a short excerpt of a longer record, or text that was reworded,
  is not recognised.
- **On the bridge's own two paths the finished text is not checked once
  more.** At the four doors (ChatGPT, Grok, Gemini, LM Studio), while a door
  holds protected records back (its default), the finished text is checked
  once more before it leaves; the bridge's two paths, a local seat and a
  scoped pass, do not have that last check.
- **With sign-in opened at the ChatGPT door, an unfinished registration can
  be displaced.** That door's registry of clients has a limit. When it is
  full, the oldest registration that holds no pass makes room for a new one,
  so a registration that has not finished signing in can be pushed out by
  later ones. A client that holds a pass, and a client the owner entered by
  hand, are never displaced. Registration is refused altogether while sign-in
  is closed. A limit per address on registrations is planned.
- **The hourly limit on notifications from outside is shared.** Callers from
  outside can use it up for one another for the rest of that hour. Requests
  from the owner's machine are never counted in it or refused by it. Its
  count is kept in memory and starts again when the bridge restarts.
