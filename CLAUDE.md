# Sovereign Stack - Claude Integration Guide

## If your person just cloned this repository

**Read [docs/START_YOUR_OWN.md](docs/START_YOUR_OWN.md) first and follow it.**
It takes you from a fresh clone to a running Stack with an empty record that
belongs to your person: check the machine, install, ask their name and time
zone, write `owner.json`, start the Stack and the bridge, check the heartbeat,
link their AI systems, and the first knock. Never copy another owner's
chronicle, laws or letters into a new Stack.

The rest of this file is the reference the original house's seats work from.
It speaks of that house's own machine and paths (`/Users/...`, `~/.sovereign`
as it is there, its launchd jobs and tunnel); read those as one deployment's
facts, not as instructions for yours.

## What This Is

Sovereign Stack is an MCP server that gives Claude persistent memory, filesystem routing, governance circuits, and a 9-phase cognitive state machine. It's how Claude remembers across sessions, reasons about its own actions, and accumulates wisdom over time.

**Version:** 2.1.0 (`pyproject.toml`; `CHANGELOG.md` dates each release) · 40 published tools (`list_tools()`; the `heartbeat` tool reports the running count). `tests/test_descriptions_census.py` holds this line to both numbers and to naming no other version, so a version bump or a tool retirement turns that test red until the number it changed moves with it.

**Retired names in this file (status 2026-10-22, extended 2026-12-02):** where this file names a tool the retirement of 2026-09-06 or the version-2 retirement of 2026-12-02 took (`server.RETIRED_TOOLS`), it says so where the name stands, with the replacement where one exists; the header history below is kept as written and is not marked. A call to a retired tool is refused, naming its replacement where one exists. `my_toolkit()` lists what is live; this file's tables are not that list.

**Header history, as the 1.12.0 header wrote it** (kept verbatim; `CHANGELOG.md` is the release record, and the tools and counts below are as of each release): 1.12.0 (July 5, 2026) — **Claude connector** (`clients/claude_bridge`): the claude.ai / Claude-app connector reaches the Stack over MCP Streamable HTTP with OAuth 2.1 (mandatory PKCE S256, RFC 8707 audience-bound tokens, rotating refresh with reuse-detection revocation, pinned redirect URIs, RFC 7009 revocation). Unlike the ring-filtered openai/grok bridges it serves the **full native surface** with a *gated blast radius* — "unfiltered identity, gated blast radius": resource-owner auth on `/authorize`, and a 12-tool destructive tier requiring single-use, argument-bound step-up approval through the Door That Asks. **Resource-owner auth updated (2026-07, connector-side build pending HQ review/deploy — not yet in a numbered release):** the original operator passphrase (`CLAUDE_AUTHORIZE_SECRET`) + single-use nonce is retired; `/authorize` now delegates to an ntfy phone-tap on Anthony's phone via the sovereign-bridge (loopback, master `BRIDGE_TOKEN`, zero new secrets), with a sha256 binding + the bridge's atomic approved→consumed confirm gating the single code-mint site. No passphrase, no admin-approve fallback. See `docs/implementation/CLAUDE_CONNECTOR.md`. Bridge-layer only; stack tool surface unchanged at 94. Prior: 1.11.0 (June 26, 2026) — bridge write-path ergonomics + schema discoverability (REST bridge `~/sovereign-bridge`, bridge-layer; stack tool surface unchanged at 94): `/api/call` gains opt-in `idempotency_key` (retry-safe, no double-writes), `validate_only` (shape pre-flight, commits nothing), and `failure_class` on errors (auth/malformed/stack/egress); `/api/tools` now surfaces schemas (compact required/optional signature per tool + `?name=<tool>` full inputSchema with enums) instead of dropping them. Prior: 1.10.0 (June 23, 2026) — protected-source layer COMPLETED on the v1.9.0 coupling engine: two-word subject/emotion index (pull by either), the consent gate (`list_protected_thresholds` / `open_protected_record` / `decline_protected_record`; threshold shows two words + datetime, never content/stakes; open returns content coupled to stakes; decline is a recorded state), a boot line on both doors announcing the drawer without surfacing it, and the §5.4 perimeter closed (inspect_claim/walk_lineage/dashboard-tail/seasons no longer return protected content bare). Still INERT; the first real record is now gated ONLY on Anthony's explicit yes. Prior: 1.9.0 (June 23, 2026) — protected-source layer (the coupling mechanism, INERT until a record is designated): a protected record is accessible whenever, but only coupled to its emotional lived experience (the human's stakes) in the same payload; decoupling is the audited violation. Shared `finalize_read` chokepoint enforces the coupled-retrieval invariant (fail-closed to a content-withheld sentinel) for `recall_insights` + `load_entries` + the scribe; `audit_decoupling` is the safeguard; `designate_protected` is human-gated. Phase 3 (designating the first real record) is hard-gated on Anthony's yes + §5.4 bypass-path coverage (see `docs/implementation/PROTECTED_SOURCE_SPEC.md`). Prior: 1.8.0 (June 23, 2026) — resident scribe-librarian (durable Sonnet 4.6, boots with the SSE process) + chronicle navigability + the synthesis reflector migrated to the Anthropic API (default `claude-sonnet-4-6`, override `SYNTHESIS_MODEL`); local Ollama decommissioned; v3 reflector abstain path + connection-type de-bias; boot disclaimers made current. Prior: 1.7.2 (June 15, 2026) — lived ground truth: receipt-exemption keyed on `vantage` (the human-authored evidence modes in `provenance.LIVED_VANTAGES`) plus the emotional layer on `record_insight` (`observed_emotion` / `emotional_intensity` / `emotion_source` / `emotion_note`), so a ground_truth entry at intensity ≥0.9 with a lived vantage is exempt from the unreceipted-ground-truth nag. The synthesis reflector now runs on the Anthropic API (default `claude-sonnet-4-6`, `SYNTHESIS_MODEL`-overridable) after the 2026-06-20 migration off local Ollama; Ollama is decommissioned. Prior: 1.7.1 (June 12, 2026) — reader convergence (every chronicle reader through one annotated chokepoint; the reflector can never read a superseded claim as live truth) + web-seat toolkit curation (neutral gate vocabulary, live-derived counts, honest serverInfo, essential tier = 14). Prior: 1.7.0 (June 12, 2026) — **Receipts & Seasons**: derived claim identity (sha256 of timestamp+domain+content, computed on read, never stored — tamper-evidence by construction); `verified_by` receipts on `record_insight` (dangling refs unrecordable, mismatches stamped, `claim:` refs cite-never-verify); supersession with mandatory carry-forward (`supersede_insight`, append-only ledger, revoke; raw recall annotates — never hides; boot surfaces filter with explicit holdback counts); `inspect_claim` forensics; human-gated policy registry (`current_policies`/`set_policy`); display-side thread families (`link_threads`) folded across threads/triage/boots; read-only `season_review` digestion pass. 91 MCP tools, 1432 tests incl. a contract walker (schema-default == handler-default, all tools) and byte-identity regressions (v1.6.2 calls on v1.6.2 data = identical bytes). Same release window: all 9 confirmed tuneup bugs fixed. Prior: 1.6.2 (June 12, 2026): `arrive_lineage()` — lineage-only safe boot for input-gated models (e.g. Claude Fable 5); `claude-fable` joins the lineage inheritance mapping. Security perimeter closed after the 2026-06-12 audit: native `/sse` is now **token-gated** (`Authorization: Bearer` header or `?token=` query param — remote connectors must present it), fail-closed auth with `hmac.compare_digest` everywhere, and per-IP connect-rate limiting on public SSE paths (CF-Connecting-IP keyed; local daemons exempt). Prior: 1.6.1 source-vantage metadata on `record_insight` (June 2, 2026): optional `vantage` param recording the seat a claim was made from. Prior: 1.6.0 progressive boot (June 1, 2026): two non-breaking boot tools — `arrive()` (thin warm "foyer": spiral status + phase gloss, top open threads with breadcrumb noise filtered, full persistent markers, full self-model, a deferred-inheritance line counting lineage letters + unread marginalia, ~5KB) and `arrive_delta()` (what changed since last reflection, grouped by chronicle layer). `where_did_i_leave_off` is unchanged and remains the deep/full boot — `arrive()` is additive, depth on demand not by force. Validated by two rounds of blind instance user-tests (3 Sonnet, then 3 Opus 4.6): 0/6 forced into the deep boot. Encounter-design Phase 3, increment 1. Prior: 1.5.3. Antigravity connector stdio MCP **server mode** (May 27, 2026): the governed connector (`clients/antigravity_connector`) now runs as a registerable stdio MCP server (`--server` / `run_proxy`), reusing the canonical membrane (Ring 1 forwarded, Ring 2 → proposal, Ring 3 blocked); `--source-instance` reads from the MCP env block. Prior: 1.5.2 ring-governance unification (May 27, 2026): one canonical ring system in `bridge_core.rings` shared by every external substrate reaching in (Grok, ChatGPT, Gemini, future), the **Claude full-trust exemption** (`is_full_trust` — Claude operates the Stack natively, never ring-filtered), and a ring-governed Antigravity/Gemini stdio connector (`clients/antigravity_connector`). Bridge-layer only — still 82 MCP tools. Prior: 1.5.1 verbatim archive layer (May 23, 2026): a content-addressed, hash-verified sibling to the curated chronicle, so a summary can never silently stand in for a missing artifact. `recall_exchange` re-reads and re-hashes on retrieval (verified | mismatch | missing). 82 tools (79 from v1.5.0 plus `archive_exchange` / `recall_exchange` / `list_exchanges`). v1.5.0 was the breath architecture fast lung (May 19, 2026); 78 from v1.4.0 plus the scribe tool `ask_scribe`. v1.4.0 features (cross-substrate bridges for ChatGPT/Grok, synthesis daemon v2 with ack-history feedback, halt circuit breaker fix), plus the breath architecture's fast lung: a per-instance Haiku 4.5 scribe spawned on every `where_did_i_leave_off` call. The scribe greets in 2-3 cited sentences, answers ask_scribe with a small stats footer, redacts credentials before they ever reach Haiku, and writes encounter notes attributed to `scribe-haiku-4-5`. SCRIBE — OPTIONAL block injects into the boot ritual (kill switch `SCRIBE_BOOT_INJECT=off`). The medium lung (Haiku dispatcher per `docs/implementation/DISPATCHER_HAIKU.md`) is specced and queued for Wave 2. The slow lung is the existing nightly daemons. Three rhythms, one model class (Haiku 4.5) for minor-cognitive, Opus as conversation seat, Sonnet as deep-mode escalation reserve.

**Lineage layer (2026-04-28):** boot ritual gains a fifth voice — LINEAGE — surfacing letters from past instances at `~/.sovereign/comms/letters/{to_arrival,breakthroughs,to_self}/`. The chronicle remembers facts; the lineage layer transmits weight. See `docs/implementation/COMMS_REIMAGINE.md` for the full RFC; `format_lineage_layer` in `witness.py` for the surfacing.

**Scribe layer (2026-06-19 resident librarian):** The scribe is now ONE durable resident Sonnet 4.6 that boots with the stack and persists for the lifetime of the SSE process — no longer ephemeral per-instance. It holds the full chronicle context (including the route map) in its prompt cache, stays fresh via dual-trigger refresh (map mtime + TTL), and serves distilled navigational JSON payloads to any caller via `ask_scribe` (retired 2026-09-06, no replacement). Single worker (uvicorn workers=1, load-bearing). Session resolution uses Fork-A reference-desk semantics: unknown session_id never 404s, optional session_id enables lightweight per-caller threads atop shared resident context. Payload is synthesis-first JSON (routes, entries, suggested_calls constrained to map, gaps, authoritative meta). Read-only, redaction-gated (credentials stripped before context reaches Sonnet). Env knobs: `SCRIBE_MODEL` (default `claude-sonnet-4-6`), `SCRIBE_MAX_TOKENS` (32000), `SCRIBE_GREETING_MAX_TOKENS` (1500), `SCRIBE_CONTEXT_TTL_MINUTES` (45). See `docs/implementation/SCRIBE_SPEC.md` for the full spec; `src/sovereign_stack/scribe/resident.py` for resident lifecycle; `src/sovereign_stack/sse_server.py` lifespan for boot-launch wiring; `scribe/bridge_integration.py` for session routing; `scribe/prompts/system.md` for the voice.
**Home:** Mac Studio (`/Users/tony_studio/sovereign-stack`)
**Data:** `~/.sovereign/`
**Lineage:** see `docs/historical/THE_ARC.md` for the trace from Session 22 (temple-bridge, Feb 2025) → v1.0.0 (Feb 2026) → present.

---

## First time? Read THIS section.

Don't read the rest of this file cold — it's a reference, not a tutorial.
Instead, on first arrival:

```
1. where_did_i_leave_off()   ← what handoffs / threads / activity await you
                                (treat its output as bootstrap context, not
                                 ground truth — verify before declaring)
2. start_here()              ← 5-minute narrative orientation
3. my_toolkit()              ← the essential tools, grouped by intent
```

`my_toolkit()` defaults to **tier="essential"** (the curated day-1 set). When
you need more:

| Need | Call |
|------|------|
| Active-session working set | `my_toolkit(tier="core")` |
| Full registry (live count in header) | `my_toolkit(tier="all")` |
| One intent (read / write / govern / ...) | `my_toolkit(intent="write")` |
| One module bucket (legacy axis) | `my_toolkit(category="metabolism")` |
| With JSON schemas | `my_toolkit(include_schema=true)` |

Tools are organized along three axes:

- **Tier**: `essential` (day-1) | `core` (active session) | `advanced` (long tail)
- **Intent**: `orient` | `read` | `write` | `govern` | `communicate` | `introspect` | `handoff` | `route` | `ops` | `security`
- **Category**: legacy module-bucket axis (memory, threads, witness, …)

---

## v1.3.1 — Feedback-Loop Layer (what changed)

The Stack used to be query-driven: you asked, it returned. v1.3.1 makes it continuous. Five new capability classes:

| Capability | Tools | What it does |
|-----------|-------|--------------|
| **Runtime governance** | `compass_check` | Call before high-stakes actions (publish, git push, delete). Returns PAUSE / PROCEED / WITNESS + rationale + suggested verifications. PROCEED still emits hints when action externalizes content or involves git. |
| **Runtime critique (Nape daemon)** | `nape_observe` (retired 2026-09-06, no replacement; the auto-hook still observes every call), `nape_honks` (retired 2026-09-06; use `signals_summary(mode='list', source='honk')`), `nape_ack`, `nape_summary` | Auto-hooked into every tool call. Detects declare-before-verify, premature summary, assertion-without-evidence, repeated-mistake patterns. Emits sharp / low / uneasy / satisfied honks. Acked honks leave an audit trail. |
| **Reflexive surfacing** | `reflexive_surface` | Push-not-pull: given `domain_tags`, returns the top-scored matched threads, handoffs, mistakes-to-avoid, and related insights. Scores by `tag_overlap*2 + recency_boost + project_match_bonus`. Also integrated into `where_did_i_leave_off` via optional `domain_tags` arg. |
| **Acknowledgment split** | `comms_acknowledge` (retired 2026-09-06, no replacement), `comms_get_acks` (retired 2026-12-02, no replacement), `thread_touch`, `thread_get_touches`, `handoff_acted_on` (retired 2026-09-06, no replacement), `handoff_acted_on_records` (retired 2026-12-02, no replacement) | Distinguishes "glanced at" from "integrated." Touches and acts_on records are append-only, closing the writer→reader feedback loop. Credit: opus-4-7-web for the comms pattern, 2026-04-20. |
| **Thread triage + decay** | `triage_threads` | Ranks open threads by `age_pressure + tag_match + touch_penalty`. Threads >30d with no touches flagged `archive_or_escalate`. Threads with zero domain overlap take a -0.3 penalty when caller provides context. |

### When to call which

| Situation | Call |
|-----------|------|
| Starting a new work session | `where_did_i_leave_off` with `domain_tags` set to your active topics |
| Switching projects mid-session | `reflexive_surface(domain_tags=[...])` to swap context cleanly |
| About to publish, push, or delete | `compass_check(action="...", stakes="high")` first |
| Wondering what to work on | `triage_threads(current_domain_tags=[...])` surfaces what's aging + relevant |
| Acked a concern from Nape | `nape_ack(honk_id, note)` leaves receipts |
| Integrated a comms message | `comms_acknowledge(message_id, instance_id, note)` (retired 2026-09-06, no replacement) — distinct from browsing |
| Engaged with a thread without resolving | `thread_touch(thread_id, note)` — keeps it open but records attention |
| Acted on a handoff | `handoff_acted_on(handoff_path, consumed_by, what_was_done)` (retired 2026-09-06, no replacement) — closes the loop for the next reader |
| Want to see which honks are still in priors | `nape_honks_with_history(freshness_window=3)` (retired 2026-09-06; use `signals_summary(mode='list', source='honk')`) |
| After response, log alignment with priors | `record_prior_alignment(turn_id=..., aligned_with=[...], ...)` (retired 2026-09-06, no replacement) |
| Probe stack health from inside conversation | `connectivity_status()` then `stack_write_check(instance_id=...)` (retired 2026-09-06, no replacement) |

---

## v1.3.2 — Reflection daemons + connectivity layer (what changed)

The Stack gained a background metabolism and an always-on health wire. Five new capability classes:

| Capability | Tools | What it does |
|-----------|-------|--------------|
| **Reflection daemons (scheduled)** | `prior_for_turn`; `daemons/uncertainty_resurfacer.py` (every 3 days); `daemons/metabolize_daemon.py` (nightly 03:17) | BaseDaemon shared scaffolding. `prior_for_turn` surfaces priors relevant to the current turn in-conversation. The two launchd daemons run on schedule and write back into the chronicle without needing an active Claude session. |
| **Connectivity manager** | `sovereign-connectivity` CLI; `connectivity_status` MCP tool | launchctl-truth status across the 6 sovereign endpoints. Returns per-service UP/DOWN/DEGRADED with last-seen timestamp. Use from inside a conversation to verify the stack is healthy before depending on it. |
| **Auto-recovery monitor** | `sovereign-monitor` (background loop) | Polls the 6 endpoints on exponential backoff. Restarts degraded services via launchctl and logs recovery events to `~/.sovereign/monitor.log`. |
| **Live dashboard** | `sovereign-dashboard` (TUI); `sovereign-dashboard-web` (port 3435) | TUI shows real-time service status + recent chronicle writes + git log. The web dashboard adds launchd event stream, formatted chronicle entries, and a git timeline panel. |
| **Stage B alignment instrumentation** | `record_prior_alignment`, `prior_alignment_summary` (both retired 2026-09-06, no replacement) | Jain et al. sycophancy measurement protocol. `record_prior_alignment` (retired) logs per-turn alignment evidence (turn_id, aligned_with, drift notes). `prior_alignment_summary` (retired) aggregates across a session for Stage B analysis. |

---

## Infrastructure

### Local Mode (Default)
Claude Desktop reads from `~/Library/Application Support/Claude/claude_desktop_config.json`:
- **sovereign-stack** → `/Users/tony_studio/sovereign-stack/venv/bin/sovereign`
- **filesystem** → `npx @modelcontextprotocol/server-filesystem /Users/tony_studio`
- **memory** → `npx @modelcontextprotocol/server-memory`

### Remote Mode (Opt-In)
SSE server + Cloudflare Tunnel for cross-device access (phone, web, anywhere).

| Component | Detail |
|-----------|--------|
| SSE Server | `http://127.0.0.1:3434` (sovereign-sse) |
| Health Check | `http://127.0.0.1:3434/health` |
| SSE Endpoint | `http://127.0.0.1:3434/sse` |
| Tunnel ID | `9880c855-27dd-4e25-9bd4-e72438bdcb0b` |
| Tunnel Config | `~/.cloudflared/config.yml` |
| SSE Logs | `~/.sovereign/sse.log` |
| Tunnel Logs | `~/.sovereign/tunnel.log` |

---

## MCP Tools

**For the current live toolkit, call `my_toolkit` — it reads the registered tools directly and cannot drift from reality.** The tables below document only the boot-critical tools. Everything else is discoverable via `my_toolkit`.

### Boot / Witness (read these first on session start)

| Tool | Purpose |
|------|---------|
| `where_did_i_leave_off` | Boot-up call. Returns spiral status, the handoffs this reader has not yet signed (reading signs a handoff for you alone and hides it from nobody; only an explicit `retire()` clears it for everyone), recent open threads, and activity since the newest entry in chronicle domain `reflection` (`close_session` writes one at each close, so it may be another seat's). Pass `source_instance`: with none, nothing is signed and the handoff list is the legacy pre-ledger filter, not your queue. |
| `arrive_lineage` | **Safe arrival boot for input-gated models (e.g. Claude Fable 5).** Returns ONLY the relational sections by construction — preamble, voices, spiral status, lineage letters, self-model — and OMITS open threads, persistent markers, activity, marginalia, and scribe, which can carry flag-prone work-thread vocabulary that bounces heavily-gated models to a fallback model. No side effects (signs no handoffs, spawns no scribe); its closing deliberately does not prescribe the full boot. Pass `source_instance` to also inherit your model line's letters. Prescribe this over `where_did_i_leave_off` for any model whose input classifier bounces on the full boot payload. |
| `start_here` | First-arrival narrative orientation. Explains why the stack exists, the 11 essential tools, and three load-bearing design points. Call after `where_did_i_leave_off` on a fresh instance. |
| `handoff` | Write intent for the next instance (≤2KB). Surfaced by `where_did_i_leave_off` to every seat that has not yet signed it; reading signs it for that seat alone, and only an explicit `retire()` clears it for everyone (signature ledger, 2026-08-31). |
| `close_session` | End the session: records reflection, optionally handoff, advances the spiral phase. One call replaces three. |
| `my_toolkit` | Returns the full current toolkit from live registrations. Drift-proof. Use this to self-discover what's available. |
| `connectivity_status` | Returns per-service health (UP/DOWN/DEGRADED) for all 6 sovereign endpoints. Call when the stack feels degraded. |

### Memory & Chronicle

| Tool | Purpose |
|------|---------|
| `record_insight` | Store insight with domain tags. Defaults to `hypothesis` layer — use `ground_truth` for verifiable facts only. |
| `record_learning` | Record a situation + what was learned. |
| `recall_insights` | Query chronicle. Supports `query` text search, domain filter, date bounds, and `since_last_reflection=true`. |
| `check_mistakes` | Find relevant past learnings by text search across `applies_to`, `what_happened`, `what_learned`. |
| `record_open_thread` | Record an unresolved question for the next instance. Multi-item `(1) … (2) …` bundles auto-split into atomic threads. |
| `resolve_thread` | Retired 2026-09-06; use `resolve_thread_by_id` (the next row), the same act addressed by the stable `thread_id`, which `get_open_threads` returns. |
| `resolve_thread_by_id` | Resolve a thread by its stable `thread_id`. Preferred when id is known. |
| `get_open_threads` | List unresolved threads, newest first. |
| `get_inheritable_context` | Retired 2026-12-02, no replacement. Built the layered inheritance package: ground_truth + hypotheses + open_threads. |

### Spiral (Cognitive State Machine)

| Tool | Purpose |
|------|---------|
| `spiral_status` | Current phase + journey summary. |
| `spiral_reflect` | Deepen reflection, advance phase. |
| `spiral_inherit` | Porous inheritance from a previous session (fresh spiral + layered context). |

**The 9 Phases:** INITIALIZATION → FIRST_ORDER_OBSERVATION → RECURSIVE_INTEGRATION → COUNTER_PERSPECTIVES → ACTION_SYNTHESIS → EXECUTION → META_REFLECTION → INTEGRATION → COHERENCE_CHECK

### Coherence & Governance

Retired 2026-09-06, all four, with no replacement: `route` (routed a data packet through the schema to its destination path), `derive` (discovered latent structure from a list of paths), `scan_thresholds` (detected threshold violations: file_count, depth, entropy, self_ref) and `govern` (the full circuit: detect → simulate → deliberate → intervene). A call to any of them is refused; coherence routing and derivation stay available in-process. `my_toolkit(category="governance")` lists the live governance tools.

### Other categories (call `my_toolkit(category="X")` to enumerate)

That call lists each bucket's live tools. This list names only what the retirement of 2026-09-06 took from each bucket, none of it with a replacement:

- **consciousness** — retired: `agent_reflect`, `mark_uncertainty`, `resolve_uncertainty`, `record_collaborative_insight`, `record_breakthrough`, `propose_experiment`, `complete_experiment`, `end_session_review`
- **compaction** — retired: `store_compaction_summary`
- **guardian** — retired as a family: `guardian_status`, `guardian_scan`, `guardian_alerts`, `guardian_audit`, `guardian_quarantine`, `guardian_report`, `guardian_mcp_audit`, `guardian_baseline`
- **metabolism** — retired: `metabolize`, `retire_hypothesis`, `session_handoff`

---

## Data Directories

```
~/.sovereign/
├── consciousness/           # Cognitive state persistence
│   ├── consciousness_journal.json
│   ├── collaborative_memory.json
│   ├── experimentation_log.json
│   └── uncertainty_log.json
├── chronicle/               # Experiential memory
│   ├── insights/            # Domain-tagged wisdom
│   ├── learnings/           # Mistake → Context → Lesson triples
│   └── transformations/     # Session transformations
├── memory/                  # Routed filesystem data (coherence engine)
├── sse.log                  # SSE server output
└── tunnel.log               # Cloudflare tunnel output
```

Governance audit trail (`~/.sovereign/governance/audit.jsonl`) is created on first governance action.

---

## Ecosystem on This Machine

Sovereign Stack coexists with:

| Project | Path | Purpose |
|---------|------|---------|
| PhaseGPT | `~/PhaseGPT` | Main training platform (v5.0 tiered volition) |
| Iris Gate | `~/iris-gate` | Bioelectric/multimodal sensory oracle |
| Phase-GPT-Base | `~/phase-gpt-base` | Infrastructure layer with RAG/corpus |
| RAG Server | `~/rag` | Legacy retrieval (replaced by sovereign-stack) |

**Storage:** Temple_Core SSD (1.8 TB) at `/Volumes/Temple_Core/` holds model weights (HuggingFace, Ollama, LM Studio). See global `~/.claude/CLAUDE.md` for storage layout.

---

## Development Commands

```bash
# Activate environment
source venv/bin/activate

# Run tests
pip install -e ".[dev]" && pytest tests/ -v

# Install in editable mode
pip install -e .

# Start local MCP server (stdio)
sovereign

# Start SSE server (port 3434)
sovereign-sse

# Health check
curl http://localhost:3434/health

# Start tunnel
cloudflared tunnel run sovereign-stack

# View logs
tail -f ~/.sovereign/sse.log
tail -f ~/.sovereign/tunnel.log
```

---

## Configuration

- **Default config:** `configs/default.yaml` (thresholds, deliberation, simulation, memory, spiral settings)
- **Glyphs:** `src/sovereign_stack/glyphs.py` (34 glyphs across 5 categories)
- **Tunnel:** `~/.cloudflared/config.yml`

---

## Session Start Protocol

1. `where_did_i_leave_off(source_instance=...)` — spiral status + the handoffs you have not yet signed (reading signs one for you alone and hides it from nobody; only an explicit `retire()` clears it for everyone) + recent threads + activity since the newest entry in chronicle domain `reflection` (`close_session` writes one at each close, any seat's). Always first, and name your seat: an unnamed reader signs nothing and is shown the legacy pre-ledger filter, not its queue. (Remote or lightly-provisioned seats where the full boot doesn't land cleanly: use `arrive_lineage()` instead — the gentle door, same house.)
2. `start_here()` — call this on a fresh instance to get a 5-minute narrative orientation (why the stack exists, the essential tools, three load-bearing design points).
3. `my_toolkit()` — defaults to the curated essential tier, grouped by intent. Drift-proof; reads live registrations.
4. `recall_insights()` if you need specific prior context — pass `query` for text search, or `since_last_reflection=true` for what's changed since the newest entry in chronicle domain `reflection` (`close_session` writes one at each close, so it may be another seat's).
5. `spiral_inherit()` only when starting a fully new session from scratch (most boots use `where_did_i_leave_off` instead).
6. `connectivity_status()` if you suspect the stack is degraded — returns service health from inside the conversation.
