# Sovereign Stack — Temple of Two

This guide lists the inputs declared by the published MCP tools.
Check [the full schemas](../mcp-tools.json) for types, defaults and conditions.
For a connected server, ask for `tools/list` to see what it offers you.

See [the manifest](../stack_manifest.json) for the version and tool count.
Regenerate this guide with `python -m sovereign_stack.manifest --write`.

| Tool | Required inputs | Other inputs |
| --- | --- | --- |
| `archive_exchange` | — | `archive_id`, `content`, `conversation_id`, `descriptor`, `limit`, `mode`, `source`, `source_id`, `tag`, `tags`, `vector_id` |
| `arrive` | — | `source_instance` |
| `arrive_lineage` | — | `full_content`, `limit_per_bucket`, `open`, `ref`, `source_instance` |
| `check_mistakes` | `context` | — |
| `close_session` | `what_i_learned` | `source_instance`, `thread`, `what_surprised_me`, `what_to_pick_up` |
| `compass_check` | `action` | `context`, `stakes`, `with_simulation` |
| `connectivity_status` | — | `format` |
| `context_retrieve` | `current_focus` | `limit`, `recent_tools` |
| `current_policies` | — | `domain`, `include_retired` |
| `descend` | — | `limit`, `month`, `offset`, `seat`, `shape` |
| `get_open_threads` | — | `coalesce_families`, `domain`, `domain_contains`, `limit`, `offset`, `with_total` |
| `handoff` | `note` | `source_instance`, `supersedes`, `thread`, `verified_by` |
| `heartbeat` | — | — |
| `inspect_claim` | `claim_id` | `verify_receipts` |
| `my_toolkit` | — | `category`, `include_schema`, `intent`, `tier` |
| `nape_ack` | `honk_id`, `note` | — |
| `nape_summary` | — | `session_id` |
| `prior_for_turn` | — | `domain_tags`, `dry_run`, `full_content`, `k`, `max_tokens`, `project` |
| `recall_insights` | — | `content_class`, `continuation`, `domain`, `domain_contains`, `end_date`, `exclude_content_class`, `exclude_superseded`, `index`, `limit`, `lived`, `offset`, `order`, `query`, `since_last_reflection`, `start_date`, `with_ids` |
| `record_catch` | `actual_cost`, `caught`, `caught_by`, `content`, `direction`, `occurred_at`, `would_have_cost` | `anthony_present`, `extra_tags`, `intensity`, `vantage`, `verified_by` |
| `record_insight` | `content`, `domain` | `carry_forward_summary`, `confidence`, `content_class`, `emotion_note`, `emotion_source`, `emotional_intensity`, `intensity`, `layer`, `observed_emotion`, `original_timestamp`, `return_claim_id`, `source_instance`, `supersedes`, `vantage`, `verified_by` |
| `record_learning` | `what_happened`, `what_learned` | `applies_to`, `original_timestamp` |
| `record_open_thread` | `question` | `context`, `domain`, `original_timestamp`, `source_instance` |
| `reflexive_surface` | `domain_tags` | `limit_per_bucket`, `project`, `recent_tools` |
| `resolve_thread_by_id` | `resolution`, `thread_id` | `source_instance` |
| `season_review` | — | `domain`, `max_candidates`, `window_days` |
| `self_model` | — | `action`, `category`, `observation` |
| `set_policy` | `domain`, `set_by`, `statement` | `by`, `policy_id`, `source_refs`, `status` |
| `signal_ack` | `signal_id`, `state` | `reason` |
| `signals_summary` | — | `limit`, `mode`, `source`, `state` |
| `spiral_inherit` | — | `full_content`, `session_id` |
| `spiral_reflect` | `observation` | — |
| `spiral_status` | — | — |
| `start_here` | — | — |
| `supersede_insight` | `predecessor_id` | `action`, `by`, `carry_forward_summary`, `reason`, `successor_id` |
| `the_ground` | — | `caught`, `direction`, `full_content`, `limit` |
| `thread_get_touches` | — | `thread_id` |
| `thread_touch` | `note`, `thread_id` | `instance_id` |
| `triage_threads` | — | `current_domain_tags`, `limit` |
| `where_did_i_leave_off` | — | `compact`, `consume`, `domain_tags`, `full_content`, `limit_per_bucket`, `project`, `source_instance`, `thread` |
