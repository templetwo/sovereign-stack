# The Gemini Door (`/gemini/mcp`)

*Added 2026-12-07. Code: `clients/gemini_bridge/` and `src/sovereign_stack/protected_guard.py`; routes in
`src/sovereign_stack/sse_server.py`. Every statement below was read from that code or its tests. Where this page
and the code disagree, the code is right.*

## What this is

A door that lets Google's Gemini reach the Stack: the Gemini app and Gemini in a terminal (the Antigravity
client). The owner chose on 2026-12-07 that Gemini gets its own door, like the ChatGPT and Grok doors, that it
reads the record directly, and that every write it makes waits for the owner's approval.

The door takes its parts from two older doors:

- **Transport and sign-in come from the Claude connector** (see `CLAUDE_CONNECTOR.md` in this folder): MCP
  Streamable HTTP, stateless, OAuth 2.1 with PKCE S256 required, passes bound to this one door, and the owner's
  phone tap on every sign-in. `clients/gemini_bridge/oauth.py` is a copy of the Claude connector's sign-in
  module with the differences listed below. The two modules share no code, and building this door did not change
  the Claude module (a test holds it byte-identical to its state after the sign-in fix of the same day).
- **Governance comes from the ringed doors** (ChatGPT and Grok): a fixed list of reads (Ring 1), a fixed list of
  writes that only ever become proposals (Ring 2), and nothing else (Ring 3: refused).

It adds one thing neither has: **protected records are held back at this door by default**, by the same guard
the bridge's seat path uses (`sovereign_stack.protected_guard`).

The door runs inside the Stack's SSE process (`sovereign-sse`). It is imported in a `try/except`: if the import
fails, only this door is turned off, the log says `Gemini door not loaded: ...`, and `/gemini/info` answers 503.

## Paths it serves

| Path | Method | What it does | Code |
|---|---|---|---|
| `/gemini/mcp` | POST | The MCP endpoint. Needs a pass from this door. | `mcp_http.handle_gemini_mcp` |
| `/gemini/mcp` | GET, DELETE, HEAD | 401 without a pass; 405 with `Allow: POST` with one (the door is stateless). HEAD answers as GET does, with no body. | same |
| `/gemini/oauth/register` | POST | Dynamic client registration (RFC 7591). | `oauth.handle_register` |
| `/gemini/oauth/authorize` | GET | Starts a sign-in: asks the bridge to push the owner's phone, shows a "Check your phone" page. | `oauth.handle_authorize` |
| `/gemini/oauth/authorize` | POST | Finishes a sign-in after the tap: issues a one-time code. | same |
| `/gemini/oauth/authorize/status` | GET | What the waiting page polls. | `oauth.handle_gemini_oauth_authorize_status` |
| `/gemini/oauth/token` | POST | Exchanges a code, or a refresh pass, for an access pass. | `oauth.handle_token` |
| `/gemini/oauth/revoke` | POST | Revokes a pass and its whole family (RFC 7009). Always 200. | `oauth.handle_revoke` |
| `/gemini/.well-known/oauth-authorization-server`, `/gemini/.well-known/openid-configuration`, `/.well-known/oauth-authorization-server/gemini`, `/.well-known/openid-configuration/gemini` | GET | Authorization server metadata (RFC 8414). All four give the same document. | `oauth.handle_authorization_server_metadata` |
| `/gemini/.well-known/oauth-protected-resource`, `/gemini/mcp/.well-known/oauth-protected-resource`, `/.well-known/oauth-protected-resource/gemini/mcp`, `/.well-known/oauth-protected-resource/gemini` | GET | Protected resource metadata (RFC 9728). All four give the same document. | `oauth.handle_protected_resource_metadata` |
| `/gemini/info` | GET | The door's manifest: endpoint, rings, the protected mode in force now. No pass needed. | `manifest.manifest` |

Every discovery form answers 200, because Google's client uses the first answer it gets, even an error. Any other
path under `/gemini/` (for example `/gemini/sse`) answers 404: there is no SSE transport at this door.

The door's public address, its issuer, is `GEMINI_BRIDGE_ISSUER` if that is set, and otherwise `PUBLIC_BASE_URL`
(without a trailing slash) followed by `/gemini`. The MCP endpoint, which is also the only audience a pass can carry,
is the issuer followed by `/mcp`; the OAuth routes are the issuer followed by `/oauth/...`. With neither setting the
door is not set up: discovery, sign-in and `/gemini/info` answer 503 and name both settings. There is no built-in
address (since 2026-12-22). Set your own public address: the steps are in [START_YOUR_OWN.md](../START_YOUR_OWN.md),
step 9.

To reach the door from outside, your tunnel or proxy must send `/gemini/...` and the root `/.well-known/...gemini`
forms above to the SSE process, not to the bridge.

### Rate limits

Per public client address (the `cf-connecting-ip` header; requests without that header, such as local ones, are
not limited), in `sse_server.py`:

- `/gemini/mcp`: a burst of 30, then 120 a minute (`GEMINI_MCP_BURST`, `GEMINI_MCP_PER_MIN`).
- every other door path, including discovery and `/gemini/info`: a burst of 10, then 30 a minute
  (`GEMINI_OAUTH_BURST`, `GEMINI_OAUTH_PER_MIN`).

Over the limit: 429 with `Retry-After: 30`, and a WARNING log line naming the address and path.

## How a client signs in

1. **Discovery.** The client reads the metadata. It says: response type `code`; grants `authorization_code` and
   `refresh_token`; code challenge method `S256` only; client authentication `none`; scope `ring1`.
2. **Registration.** The client posts its redirect addresses. Only these are accepted, compared by parsed host
   and path, never by text prefix:
   - `https://oauth-redirect.googleusercontent.com`, `https://oauth-redirect-sandbox.googleusercontent.com` or
     `https://oauth-redirect-test.googleusercontent.com`, with a path `/r/<segments>` or `/a/<segments>`; no port,
     user part, query, fragment, percent sign, backslash, empty or dot segment; at most 512 characters;
   - exactly `https://antigravity.google/oauth-callback` (the terminal client).

   One address outside these refuses the whole registration. The door answers with a client id and no client
   secret (`token_endpoint_auth_method: none`), whatever the client asked for. An identical repeat registration
   (same addresses, same name) returns the existing client. The registry holds at most 50 clients; when full, the
   oldest client that never received a pass is removed, and if none can be removed the answer is 429
   `registration_limit_reached`. Each registration request leaves one INFO log line with the body's key names and
   the values of five fields only (`token_endpoint_auth_method`, `grant_types`, `response_types`, `scope`,
   `application_type`), each cut to 120 characters.
3. **Authorize (GET).** The client must be registered, the redirect must be one it registered, and a code
   challenge with method `S256` must be present (`plain` and a missing challenge are refused). A `resource`
   value is optional; if present it must name this door's MCP endpoint. The door then asks the bridge
   (loopback, `POST /api/approval/request`, with `BRIDGE_TOKEN`) to create an approval and push the owner's
   phone. The push names the Gemini door. The browser gets a "Check your phone" page with a two-word code to
   match against the one on the phone. If the bridge cannot be reached, or `BRIDGE_TOKEN` is not set, the answer
   is 503 and nothing is created.
4. **The owner's tap.** Only the owner's tap on the phone approves. The waiting page polls
   `/gemini/oauth/authorize/status` every 5 seconds and stops after 15 minutes (the page's own script). A status
   other than `approved`, `denied` or `expired` is shown as `pending`.
5. **Authorize (POST).** The page posts the request back. The door recomputes a sha256 binding over the client
   id, redirect, audience and code challenge and compares it, in constant time, with what the GET stored; then it
   asks the bridge to confirm the approval (an atomic approved-to-consumed step). Only `{approved: true}` issues a
   code. The browser is sent back to the client's redirect with an HTTP 200 page that carries a meta refresh and
   one plain link ("Continue to Google"), not with a 302. A deny goes back the same way with
   `error=access_denied`, and only ever to a pinned address.
6. **Exchange.** `POST /gemini/oauth/token` with the code, the PKCE verifier and the client id. The client id may
   come in the form body or in an `Authorization: Basic` header (the user part, form-url-decoded; the password
   part is ignored, because this door issues no secret). If both carry an id and they differ, or the Basic header
   is malformed, the answer is `invalid_client`. A code is single use: it is removed as soon as it is found,
   whatever happens next. Every exchange request leaves one INFO log line with the grant type, where the client
   id came from (`body`, `basic` or `none`) and the outcome word; never a code, verifier, pass or client id.

A code, an access pass and a refresh pass are checked against the exact shape this module mints before any file
name is built from them; a value of any other shape is answered "not found".

### Lifetimes

| What | How long | Setting | Code |
|---|---|---|---|
| One-time code | 600 seconds | none (fixed) | `oauth.CODE_TTL_SECONDS` |
| Access pass | 3600 seconds | `GEMINI_ACCESS_TOKEN_TTL` | `oauth.ACCESS_TOKEN_TTL_SECONDS` |
| Refresh pass | 30 days from issue, or from its last refresh | `GEMINI_REFRESH_TOKEN_TTL` | `oauth.REFRESH_TOKEN_TTL_SECONDS` |
| Approval file (what an authorize GET promised its POST) | 3600 seconds by file time, then removed at the next prune (every mint and refresh, and every authorize GET); four times the longer of the bridge's pending window and the waiting page's stop, both 900 seconds | none (fixed) | `oauth.APPROVAL_FILE_MAX_AGE_SECONDS` |

**Refresh passes do not rotate**, because Google's connected-apps guidance asks a server to return the same
refresh token and extend its expiry. A refresh returns the same refresh pass, moves its expiry 30 days out from
that moment, and issues a new access pass in the same family. So a connection that keeps refreshing never ages
out; revocation is its only end. There is no reuse detection (nothing is rotated to be reused). Revoking any pass
of a family first writes the family's ended marker, then removes all its access passes and marks its refresh pass
revoked (see "Ending a connection").

### Which passes open the door

Only an access pass this door issued, for this door's audience, sent as `Authorization: Bearer <pass>` (the scheme
name in any case, `bearer` or `BEARER` too; only the first Authorization header is read). Not the
bridge's master `BRIDGE_TOKEN`, not a pass from another door, not a query-string token. There is no static key
for this door: its identity is registered with an empty bearer-token setting, so `GEMINI_BRIDGE_TOKEN` is not
read at all. The pass's record must carry a family id, and its family must not have been ended (the ended marker
is checked on every request). A request without a valid pass gets 401 with a `WWW-Authenticate` header that points to the
protected-resource metadata.

## What a signed-in client may do

### MCP at this door

Each POST must be one JSON-RPC 2.0 frame, at most 1 MiB (`GEMINI_MAX_MCP_BODY_BYTES`; over it: 413). Batches,
responses, a wrong `jsonrpc`, a bad id, non-object `params` and extra top-level members are
refused with HTTP 400 before the MCP server sees them (a request's id must be a string or an integer).
Served methods: `initialize`, `ping`, `tools/list`, `tools/call`, and the notifications `notifications/initialized` and `notifications/cancelled`. Another
well-formed request gets JSON-RPC `-32601 Method not found` at HTTP 200; another well-formed notification gets
202 and is dropped.

At `initialize` the door sends instructions: a short note about the door (writes are proposals, some records
are held back, the tool list is fixed when you connect) followed by the Stack's arrival guide. Results are one
text item (JSON text when the Stack answers with structured data), never `structuredContent`. Every published tool carries all four annotation hints
(`readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`) and no `outputSchema`.

### Reads (Ring 1)

`arrive`, `arrive_lineage`, `check_mistakes`, `compass_check`, `connectivity_status`, `context_retrieve`,
`current_policies`, `get_open_threads`, `heartbeat`, `inspect_claim`, `nape_summary`, `prior_for_turn`,
`recall_insights`, `reflexive_surface`, `season_review`, `self_model` (when `action` is `read` or absent),
`spiral_status`, `start_here`, `the_ground`, `thread_get_touches`, `triage_threads`, `where_did_i_leave_off`.

That is the shared ring list (`bridge_core.rings.CANONICAL_RING_1`) plus `heartbeat`, minus `witness_boot` (no
door serves it) and `spiral_inherit` (it rotates the Stack's spiral session, which is a change, not a read).
Their argument schemas are the ones the ChatGPT door publishes.

Three more are answered by the door itself, never sent to the Stack:

- `my_toolkit`: the exact list this door publishes;
- `verify_proposal(proposal_id)`: whether a proposal really is in this door's queue (`found: false` means the
  write was not filed);
- `list_bridge_proposals(status, limit)`: proposals in this door's queue. `status` must be one of `pending`,
  `approved`, `committed`, `commit_failed`, `rejected`, `needs_revision` (default `pending`); `limit` 1 to 100
  (default 10).

**Reads are not all free of writes.** Every Stack read writes the Stack's own bookkeeping files
(`calls/calls.jsonl`, `nape/observations.jsonl`, and `spiral_state.json` with no session change). Beyond that,
four tools write something, and are published with `readOnlyHint: false`:

| Tool | What it writes |
|---|---|
| `where_did_i_leave_off` | signs the handoffs it shows for its reader, and writes the scribe's resident state |
| `heartbeat` | its first call writes the signal ledger |
| `prior_for_turn` | appends to the priors log |
| `self_model` | with an `action` other than `read`, files a proposal (see below) |

These writes go to the live record directly; they are not proposals. The table is
`mcp_http.READS_THAT_WRITE`, and a test fails if a tool marked read-only writes anything else.

Reads go to the bridge's `/api/call` (default `http://127.0.0.1:8100`, setting `SOVEREIGN_BRIDGE_URL`) with the
master `BRIDGE_TOKEN` from the SSE process's environment, with a 30-second timeout. That one function
(`_bridge_call_tool`, called only from `governed_read`) is the door's only path to the Stack.

### Writes (Ring 2): proposals, never writes

| Tool | Becomes, when committed |
|---|---|
| `propose_insight` | `record_insight` |
| `propose_learning` | `record_learning` |
| `record_open_thread` | `record_open_thread` |
| `handoff` | `handoff` |
| `self_model` (update) | `self_model` |
| `end_bridge_session` | `close_session` |
| `thread_touch` | `thread_touch` |

A call writes one JSON file to this door's own queue, `<root>/gemini_bridge/pending_writes/`, plus one event in
the queue's hash-chained audit, and nothing else. The reply begins `PROPOSAL CREATED: not committed.` and gives
the `proposal_id`, tool, commit target, risk level, status and source name. Nothing in the door's package can
commit (a test checks the source for any call to `commit_pending_write` or `live=True`). A proposal reaches the
record only when the owner commits it (see "How the owner controls the door").

### Rules on every call

- **Published names only.** Any other name is refused (a retired tool gets its retirement text).
- **Declared arguments only.** An argument the tool's schema does not declare is refused, and so are
  `original_timestamp` and any name starting `_bridge_`, even if a schema declares them.
- **The name a call carries is pinned.** Where a tool takes `source_instance`, the door keeps the client's value
  only if it reads as a Gemini name (`gemini`, then up to four parts of 1 to 32 characters from `a-z`, `0-9` and
  `.`) and contains none of the words `claude`, `anthropic`, `gpt`, `openai`, `chatgpt`, `grok`, `xai`, `hq`,
  `house`, `codex`. Anything else becomes `gemini-google`. The same rule names proposals. This applies with the
  protected switch in either position.
- **Nothing raw goes back.** An unexpected failure answers a fixed sentence (`REFUSED: the Gemini door could not
  certify this response, so it is withheld whole and nothing is returned.`); the log gets the exception's class
  name only.

## Protected records

A record the owner has designated protected (listed in `<chronicle>/protected.jsonl`) is **held back at this door
unless the owner turns the hold off**.

### The switch

- **Name:** `GEMINI_DOOR_PROTECTED_RECORDS`, in the SSE process's environment.
- **Opens only with exactly** `as-chatgpt-door`. Unset, empty, any other spelling, other case or added spaces:
  the hold stays on.
- **Read on every read call** (`mcp_http.protected_mode`). The door offers no tool and no route that changes it.
  Setting it is the owner's decision alone; in a deployment it is part of the service's environment, so it
  changes only when the service is restarted with a new value.
- **Shown** at `/gemini/info` (`protected_records.mode`: `held` or `as-chatgpt-door`) and in every audit row.

With the switch open, the door applies no filter at all: it returns what the Stack returns on the bridge's master
path, which is what the ChatGPT door returns for the same call (a test checks they are equal). The identity pin
still applies.

### What "held" does, on every read

1. The designation list is read fresh. If it cannot be read, **every** read is refused (see the fixed sentence
   below), not only chronicle reads.
2. `inspect_claim` asked for a designated record by full id or by any prefix is refused.
3. A tool the guard has not classified (`protected_guard.TOOL_CLASSES`) is refused.
4. The text of every designated record (each content field of 8 characters or more) and its stakes text (from
   the archive layer, verified by the Stack's own reader) are loaded. If any designated record cannot be found,
   or has no field long enough to search for, or a stakes archive does not resolve or verify, every read is
   refused.
5. The read is sent to the Stack.
6. Designated entries are removed from the answer wherever they appear in a list, or replaced by a fixed
   `{"withheld": "protected", ...}` stub where one is a dictionary value or the whole answer. Then any copy of a
   designated text in any string (the whole text, or any 40-character window of it) is replaced by
   `[withheld: protected]`.
7. **The last look.** The final text about to leave is checked once more for every designated text, also in its
   JSON-escaped and doubly escaped forms and in folded and upper case. If any is found, the whole answer is
   withheld.
8. The answer ends with one line: `held back at this door: N protected item(s); protected: held` (or
   `protected: as ChatGPT's door` with the switch open). The line carries a count and the mode only.

When the guard cannot certify a read (steps 1 and 4, a bound reached, or any failure while filtering), the caller
gets one fixed sentence: `REFUSED: this read is withheld because the protected records could not be certified at
the Gemini door.` The detail goes to the server log only. When nothing is designated, steps 4, 6 and 7 do
nothing and the count is 0.

Bounds that refuse a read when reached: a chronicle scan over 20,000 files or 64 MiB; designated texts over
4 MiB in total; a response with over 4 MiB of text or over 200,000 nodes.

## How the owner controls the door

- **Every sign-in needs the owner's tap.** There is no passphrase, no admin approval and no static key.
- **Every write waits for the owner.** The queue is handled with the shared `bridge` command:

  ```bash
  bridge --source=gemini list-pending [--status pending|approved|committed|rejected|needs_revision|all]
  bridge --source=gemini show <proposal_id>
  bridge --source=gemini approve <proposal_id> --by <your name>
  bridge --source=gemini reject <proposal_id> --reason "..." --by <your name> [--revoke-approval]
  bridge --source=gemini needs-revision <proposal_id> --notes "..." --by <your name>
  bridge --source=gemini commit <proposal_id> --by <your name>          # dry run: shows the exact call
  bridge --source=gemini commit <proposal_id> --live --by <your name>   # the real write
  bridge --source=gemini retry <proposal_id> --by <your name>           # re-arm a commit_failed proposal
  bridge --source=gemini audit-tail [--n 20] [--proposal-id <id>]
  bridge --source=gemini verify-chain
  ```

  A proposal id may be given by its first 8 characters. `--by` must name a person or program; empty names and
  placeholder words such as `unknown` are refused. A commit needs status `approved`. A `ground_truth` proposal
  needs a receipt. A proposal the queue rates `critical` commits only if it was filed with
  `compass_check_result` `PROCEED`; that value is the proposing client's own argument, and the door does not
  check it. `commit --live` sends the write to the bridge at the fixed address `http://127.0.0.1:8100`
  (`BridgeContext.bridge_rest_url` in `clients/gemini_bridge/__init__.py`) and needs `BRIDGE_TOKEN` in the
  environment of the shell that runs it.
- **The protected switch** (above) is the owner's alone.
- **Ending a connection.** A sign-in makes one token family: a refresh pass and the access passes minted from
  it. The owner ends families with the door's own command, run in the shell where the door's root is set (the
  same `SOVEREIGN_ROOT`, else `~/.sovereign`, as the door; nothing needs reinstalling):

  ```bash
  python -m gemini_bridge.cli list                     # one row per family
  python -m gemini_bridge.cli revoke <family-prefix>   # end one family
  python -m gemini_bridge.cli revoke-all               # end every family
  ```

  Every form first prints `root:` and `store:`, the folders it acts on; compare `root:` with the server's own
  `SOVEREIGN_ROOT` before trusting a count. A store with no sign-in record at all is said out loud (`list` adds a
  note, `revoke-all` exits 1), because a mistyped root looks exactly like that: importing the door's sign-in
  module creates an empty store wherever the root points. Like the Claude connector's command
  (`clients/claude_bridge/cli.py`) it asks for no confirmation: `revoke` and `revoke-all` act at once.
  `list` shows the first 12 characters of each family id (the `family` of the door's audit), the client's name
  (control characters replaced, cut to 40 characters), when the family was issued, last refreshed and expires
  (in the time zone `owner.json` names, else UTC, said on the line above the table), and its status (`active`,
  `revoked` (any family with an ended marker), `expired`, or `no family (refused)`); never a pass, a full family id, a client id or a file name. `revoke` ends the one family
  whose id starts with the prefix; a prefix that matches none or more than one changes nothing, says so and exits 2;
  a family with nothing left to end changes nothing and exits 1. `revoke-all` ends every family, including records
  that carry no family id (shown as `(none)`; the door refuses those anyway), and prints how many families and
  records it ended. A family ended before markers existed is given its marker and counted as ended.

  **An ended family stays ended.** Ending a family (by this command or by the revoke route) FIRST writes a marker
  for it, an empty file `oauth/ended/<sha256 of the family id>` (the name never shows the id), and only then deletes
  its access passes and marks its refresh pass revoked. The door checks the marker at every use: an access pass of
  a marked family gets 401, and a refresh of it answers `invalid_grant`, both before anything is minted and again
  after the refresh's own save. So a refresh the server was answering at the moment of the revoke cannot bring the
  family back: if it wrote its records back as active and minted an access pass, it sees the marker, removes that
  pass, writes the refresh pass back as revoked and answers `invalid_grant`; and if it stopped before that second
  look, the marker alone still refuses both. No lock is taken (this code serves every door). Markers are never
  removed (family ids are random and never reused).

  The client registry is kept (unlike the Claude connector's `revoke-all`), so the client signs in again with the
  owner's tap and no new registration. The command writes nothing outside `<root>/gemini_bridge/oauth/` except one
  audit row per family ended (below). It then reads the store again and says `NOT DONE` and exits 1 if a family it
  ended has no marker (the marker could not be written; the error is printed) or a `(none)` record still reads
  live. A client can also end its own family with `POST /gemini/oauth/revoke` and any pass of it.
- **Closing the door.** Route nothing under `/gemini/` to the SSE process, or remove the package: the import
  fails, the door turns off, and the rest of the Stack keeps running.

## The door's audit

Under `<root>/gemini_bridge/audit/`:

- **`door_calls.jsonl`**, one row per tool call, with exactly these fields: `time_eastern` (ISO time in
  America/New_York), `event` (`call`; `first_ring2_call` the first time a token family files a proposal; `owner_revoke`, below),
  `tool` (the name if it is one of this door's names or a retired name, else `unknown`), `ring`, `outcome`,
  `held` (the count), `family` (the first 12 characters of the token family id) and `mode` (`held` or
  `as-chatgpt-door`). No argument values and no result text. The owner's command adds one row per family it ends:
  event `owner_revoke`, tool `-`, ring `null`, outcome `revoked`; its `mode` is the protected mode of the shell
  the command ran in, not the server's. Outcome words: `revoked` (owner's command only), `served`, `local`,
  `proposal_created`, `proposal_rejected`, `retired`, `refused_unknown`, `refused_shape`,
  `refused_undeclared_argument`, `refused_reserved_argument`, `refused_status`, `refused_protected`,
  `refused_uncertified`, `withheld_last_look`, `refused_unrouted`, `failed`, and `seen` (on the first-proposal
  row).
- **`audit.jsonl`**, the queue's hash-chained log (shared `bridge_core` format, times in UTC): one event per
  proposal created, approved, rejected, committed and so on, with `event_type`, `proposal_id`, `actor`,
  `substrate`, `timestamp`, `prev_hash`, `details` and `audit_hash`. `bridge --source=gemini verify-chain` checks
  it.
- **`ring2_families/`**, one empty marker file per token family that has filed a proposal (named by a hash of the
  family id), which is how the first-proposal row is written only once.

## Storage

Under `<root>/gemini_bridge/`, where `<root>` is `SOVEREIGN_ROOT`, or `~/.sovereign` when that is not set:

| Path | Holds |
|---|---|
| `oauth_clients.json` | registered clients |
| `oauth/codes/`, `oauth/tokens/`, `oauth/refresh/` | one-time codes, access passes, refresh passes (one file each) |
| `oauth/ended/` | one empty marker per ended token family, named by the sha256 of the family id; never removed |
| `oauth/approvals/` | what each authorize GET promised, for the POST's binding check; removed by the approved POST, or by the prune once older than an hour |
| `pending_writes/` | the proposal queue |
| `audit/` | the audit files above |

The door's folder, `oauth/` and the five folders under it are set to mode 0700 at import, and the sign-in files (codes, passes,
approvals, ended markers, `oauth_clients.json`) are written 0600. The queue and audit folders are created by the shared
`bridge_core` code with no special mode.

## Settings

| Setting | Default | Read | Used for |
|---|---|---|---|
| `PUBLIC_BASE_URL` | unset | at import (door); per call (bridge) | the address the issuer is built on when `GEMINI_BRIDGE_ISSUER` is not set |
| `GEMINI_BRIDGE_ISSUER` | unset | at import (door); per call (bridge) | issuer, MCP endpoint and audience. The bridge reads it too, to label the phone push; if only one process carries a non-default value, the push says "Claude connector". |
| `GEMINI_DOOR_PROTECTED_RECORDS` | unset (hold) | every read | the protected switch |
| `BRIDGE_TOKEN` | unset | at import (sign-in); every read (reads); at commit (CLI shell) | the door's outbound calls to the bridge. Never accepted at the door. Unset: sign-in answers 503 and every read answers a Stack error. |
| `GEMINI_DOOR_BASE_URL` | `http://127.0.0.1:8100` | at import | the bridge for the phone-tap approval calls |
| `SOVEREIGN_BRIDGE_URL` | `http://127.0.0.1:8100` | every read | the bridge for reads |
| `GEMINI_ACCESS_TOKEN_TTL` | `3600` | at import | access pass lifetime, seconds |
| `GEMINI_REFRESH_TOKEN_TTL` | `2592000` (30 days) | at import | refresh pass window, seconds |
| `GEMINI_MAX_REGISTERED_CLIENTS` | `50` | at import | registry size |
| `GEMINI_MAX_OAUTH_BODY_BYTES` | `65536` | at import | body cap on the sign-in routes (over it: 413) |
| `GEMINI_MAX_MCP_BODY_BYTES` | `1048576` | at import | body cap on `/gemini/mcp` (over it: 413) |
| `GEMINI_MCP_BURST`, `GEMINI_MCP_PER_MIN` | `30`, `120` | at import | rate limit on `/gemini/mcp` |
| `GEMINI_OAUTH_BURST`, `GEMINI_OAUTH_PER_MIN` | `10`, `30` | at import | rate limit on the other door paths |
| `SOVEREIGN_ROOT` | `~/.sovereign` | at import (door storage); every read (guard) | where the door's files live |
| `SOVEREIGN_CHRONICLE` | `<root>/chronicle` | every read | where the guard finds the designation list and the records |
| `owner.json` in the root | none | per page | the owner's name on the waiting page and in the proposal reply |

The door reads no other file of its own. `GEMINI_BRIDGE_TOKEN` is not read.

## Known limits

- **The Gemini app has not been shown to finish signing in through this door.** A terminal client that speaks
  MCP with OAuth (Gemini in the Antigravity client) has connected and used the door. The Gemini app's own
  account-linking step has not yet been shown to work with it. The door answers the approval form with a page
  rather than a 302, and accepts the client id in a Basic header at the exchange, because public reports from
  other developers describe Google's client needing both (the reasons are in the comments beside that code);
  whether that is enough is not yet known.
- **The tool list is fixed when a client connects.** A stateless door sends no `tools/list_changed`; the Gemini
  app refreshes with its "Sync schema" control, and the terminal client re-reads the list when it reconnects.
- **What the last look does not catch** (stated in the code beside it): a fragment shorter than 40 characters of
  a longer designated text; text changed in other ways (HTML entities, percent-encoding, base64, a different
  Unicode normal form, changed spaces or punctuation, translation or paraphrase); and the door's own answers
  (`my_toolkit`, `verify_proposal`, `list_bridge_proposals`, proposal replies), which do not pass through the
  guard. A designated text of 8 to 39 characters is matched only whole, and because the last look withholds the
  whole answer, a short text that also appears in ordinary prose would withhold every read containing it.
- **Designating a record with no content field of 8 characters or more refuses every read** at this door until
  it is fixed.
- **A connection that keeps refreshing never expires**; the owner's command (see "Ending a connection") is how one
  ends.
- **After a revoke that met a refresh, files can read live while the door refuses them.** If the server stopped
  between its save and its second look, an active-looking refresh record and an access pass stay on disk; the
  marker refuses both, and `list` shows the family `revoked`. Running `revoke` or `revoke-all` again clears them.
- **A tombstone is dropped by its issue time, not its revoke time.** The prune removes a revoked refresh pass once
  it was issued more than the refresh window ago, so a family kept alive by refreshing for over 30 days loses its
  tombstone soon after it is ended; its refresh then answers `invalid_grant` "not found" rather than "revoked".
  The marker is unaffected.
- **Ended markers are never removed.** One empty file per family ever ended; a family exists only after a
  sign-in with the owner's tap.
- **The commit check for a critical proposal rests on the client's own `compass_check_result`** (see above).
- **Bridge addresses are set in three places**: `GEMINI_DOOR_BASE_URL` (sign-in), `SOVEREIGN_BRIDGE_URL`
  (reads) and a fixed address for `commit --live`.
- **Audit times are in America/New_York** whatever the owner's time zone in `owner.json`; the queue's
  hash-chained audit uses UTC.
- **The scope a client asks for is recorded and shown on the waiting page but not checked.** The rings in code
  decide what a pass may do, whatever scope it carries.
- **A built package was not built and tried.** `clients/gemini_bridge` is in the package list for a built wheel
  in `pyproject.toml` (`[tool.hatch.build.targets.wheel] packages`), and
  `tests/test_gemini_door_wheel_packages.py` holds every `clients/` package that `sse_server.py` or
  `bridge_core/cli.py` imports to that list; no wheel was built to check what it contains.
- **An approval file is kept up to an hour.** A sign-in that was denied, expired or abandoned leaves its file under
  `oauth/approvals/` until the next prune after it is 3600 seconds old (see Lifetimes). The prune looks at no more
  than 500 files in a call, as the token prune does, so a folder holding more than that is cleared over several
  calls. A POST for an approval more than an hour after its GET is refused as an unknown approval; the waiting page
  never submits after its 15 minutes.
- **Some refusal texts still say "seat"**, because the guard's texts were moved from the bridge's seat path
  unchanged.

## Tests

The door's tests are `tests/test_gemini_door_*.py` (with the helpers `tests/_gemini_door_harness.py` and
`tests/_gemini_fc_common.py`); the guard's are `tests/test_protected_guard_move.py` and
`tests/test_protected_guard_hardening.py`; the phone-push label's are `bridge/tests/test_approval_label.py` and
`bridge/tests/test_approval_label_exact.py`. Run them from the repository folder with an empty environment and a
throwaway home, so no setting from your shell reaches them and no test can find a real record; the two bridge
addresses the door reads from its environment point at a closed port:

```bash
H="$(mktemp -d)"; mkdir -p "$H/.sovereign"
env -i PATH="$PATH" HOME="$H" SOVEREIGN_ROOT="$H/.sovereign" T2HELIX_ROOT="$(mktemp -d)" \
  SOVEREIGN_BRIDGE_URL=http://127.0.0.1:9 GEMINI_DOOR_BASE_URL=http://127.0.0.1:9 \
  SCRIBE_BOOT_GREETING=off PYTHONPATH="$PWD/src:$PWD/clients:$PWD/bridge" \
  python -m pytest tests/test_gemini_door_*.py tests/test_protected_guard_move.py \
    tests/test_protected_guard_hardening.py bridge/tests/test_approval_label.py \
    bridge/tests/test_approval_label_exact.py -q
```

Before trusting the result, check which code was imported:
`python -c "import sovereign_stack, gemini_bridge; print(sovereign_stack.__file__, gemini_bridge.__file__)"`
under the same settings should print paths inside this repository.

What the tests hold, by file:

| File | Holds |
|---|---|
| `test_gemini_door_auth.py` | redirect pinning, PKCE S256, the tap as the only way to a code, no-rotation refresh, passes from other doors refused, parity with the Claude sign-in module and its named differences |
| `test_gemini_door_presented_values.py`, `test_gemini_door_approval_status.py` | a presented code, pass or approval id of the wrong shape reads and removes nothing and reaches no bridge route |
| `test_gemini_door_fc_p1` to `_p5` | Basic-header client id, the registration log line, the page instead of a 302, HEAD, the exchange log line |
| `test_gemini_door_reads.py` | with the hold: no designated text in any read, ordinary text still returned, the held line, refusals when the list or texts cannot be loaded, unclassified tools refused, the exact switch value, annotation truth |
| `test_gemini_door_round1_fixes.py` | the last look, the identity pin, fixed refusals, the status list, reserved argument names, audit wording |
| `test_gemini_door_writes.py` | every write is one proposal and nothing lands, the drain sees the queue, nothing commits live, only one path to the bridge, the audit rows |
| `test_gemini_door_framing.py`, `test_gemini_door_frame_methods.py` | the frame gate, protocol version, 405s, the published list and its hints |
| `test_gemini_door_routes.py` | every route and discovery form, no SSE transport, the info route |
| `test_gemini_door_limit_logs.py`, `test_gemini_door_log_safety.py`, `test_gemini_door_uncertified_refusal.py` | a reached limit says so in the log; no held text in a log, reply or audit row |
| `test_gemini_door_label_real_audience.py` | the push says "Gemini door" only for this door's own audience |
| `test_gemini_door_house_words.py` | the registry-full answer and the guard's unreadable-index docstring say "the owner"; the guard's move docstring counts its edits truly; the prune and revoke docstrings say what this door does |
| `test_gemini_door_approval_prune.py` | an approval file older than the bound is removed and a younger one kept, a sign-in in flight still completes, nothing outside `approvals/` is touched, the bound follows its two sources |
| `test_gemini_door_family_ended.py` | a refresh racing the owner's revoke (load, revoke, save and mint) does not survive it, with or without the server's second look; the marker's name, folder and modes; a marker for one family changes nothing for another; a record with no family id is refused and none can be minted |
| `test_gemini_door_owner_cli.py` | the owner's command: `list` shows no secret, `revoke` ends one family and only it, `revoke-all` ends all, a new sign-in then needs the tap, nothing outside `oauth/` moves but the audit file, the same root as the door when run as a module |
| `test_gemini_door_bearer_scheme.py` | the scheme name in any case is served; other schemes, no pass, two words and a second header are refused |
| `test_gemini_door_wheel_packages.py` | every `clients/` package the SSE server or the `bridge` command imports is in the built wheel's package list |
