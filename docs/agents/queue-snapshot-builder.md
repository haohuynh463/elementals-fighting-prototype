# Queue snapshot builder (Issue #141)

Owner: Dev-Presentation. Code: `tools/agents/queue_snapshot/queue_snapshot.py`;
tests: `tools/agents/queue_snapshot/test_queue_snapshot.py`.

## Why

The queue-ready audit validator (PR #257) only accepts a hand-built
snapshot JSON. Without a machine adapter, turning the real STATUS
body plus the approved/next queues into that snapshot still depends on
Lead assembling the input by hand, so an idle role with no ready work
can stay invisible. This builder is that adapter: read-only,
fail-closed, deterministic. It never writes GitHub, STATUS, or any
queue, and it never guesses readiness.

## Inputs

```bash
python3 tools/agents/queue_snapshot/queue_snapshot.py \
  --status status.txt --approved approved.json --next next.json
```

Each flag takes a file path or `-` (stdin, at most one input). All
three flags are required exactly once; any CLI error is one JSON line
with exit `2`, never a traceback or usage text.

### STATUS body text

Strict header, then one role line per worker role:

- Header lines before the role block: `updated:` (ISO-8601 with
  timezone), `main:` (7–40 lowercase hex), `open_PRS:` (non-negative
  integer), `agent-status:` (`seq=<int>` plus optional `g/p/t/q/c/f/l`
  integer counters; `f` is the Flex counter), optional `mode:` token. Missing, duplicated, or
  mistyped header fields fail closed; unknown header lines fail
  closed. The role block is the contiguous block under the header; the
  first prose/heading line ends it and everything below is ignored
  history, except a `Flex:`/`Worker:` line, which is recognized at
  any valid position (the real STATUS appends Flex below the
  prose) and counted.
- Exactly the five canonical worker roles (`Dev-Gameplay`,
  `Dev-Presentation`, `Dev-Platform`, `Character/Content`, `QA`),
  each once. Missing, duplicated, unknown, or case-mismatched roles
  fail closed. `Flex` is a sixth worker role (Lead decision,
  Issue #315 ASSIGN 8172110206): valid in the STATUS block and in
  queue items, with the same lifecycle as the core five and the
  existing `Worker` alias normalized to `Flex`. Its STATUS line is
  not required (a STATUS without Flex keeps `role_count` 5), but a
  Flex line inside the block or appended below the prose is
  validated and included in the snapshot (`role_count` 6); a second
  Flex line anywhere is a duplicate role. A
  `Lead: state:production; ...` line is optional, validated, and
  then ignored (not part of the snapshot).
- Role line fields are `key:value` segments separated by `;`.
  Duplicate or unknown fields fail closed. Known states: `idle`,
  `assigned`, `claimed`, `working`, `blocked`, `needs-help`,
  `pickup-late`, `long-running`, `done` (`production` is Lead-only).
- An active state must carry `assigned` (`#<issue>`), `event_id`,
  `work_key`, `checkpoint`, and `deadline` (ISO-8601 with timezone,
  checkpoint not after deadline). An `idle`/`done` line may keep
  `assigned`/`event_id` from its most recent assignment as history
  (the real STATUS does; Lead decision 8172110206): both are
  format-validated, never treated as active work, and never
  produce a queue item. Carrying a live value for `work_key`/
  `checkpoint`/`deadline`/`head` on `idle`/`done` still fails
  closed (the literal `none` is accepted as "nothing held").
  A per-role `main` stamp older than the header main is likewise
  historical data, not an error; only a malformed stamp (not
  7–40 lowercase hex) fails closed, and the header main stays the
  snapshot source stamp. Per-role `open_prs`, when present, must
  still agree with the header. Queue-document `main` stamps must
  still agree with the header by hex prefix (header 7 hex vs
  full 40 are the same stamp). A `fence:<int>` field is accepted
  and validated. Regression: the STATUS seq2397 header + role
  block (four idle lines with assigned/event_id history, two stale
  role mains, Flex line below the prose) builds `rc0` and renders
  byte-stable; disabling any one relaxation turns its test red.

### Approved/next queue JSON

Each document is either a bare list of items, or an object carrying
the list under exactly one of `queue`/`items`/`next_queue`/`next-queue`
(the shapes the existing producers emit), with optional `version`,
`status_seq`/`seq`, `main`, `generated_at`, `updated_at`,
`observations`, `surface`. Unknown top-level keys fail closed;
`status_seq`/`main` stamps, when present, must match STATUS.

Corrupt JSON, non-UTF8 bytes, duplicate JSON keys, `NaN`/`Inf`, and
huge integers (>18 digits) fail closed. Every string and object
key in both queue documents — including fields that would be
accepted and dropped (`title`, `note`, nested producer data) — is
validated recursively: a lone surrogate (`\ud800`), DEL, or C0
control character (other than tab/CR/LF) anywhere fails closed
with `<label>_invalid_string_character`, never a traceback or a
false pass. The STATUS text is checked the same way
(`status_invalid_character`), and the one-line JSON output is
ASCII-escaped so rendering can never raise `UnicodeEncodeError`. Every item must carry
`work_key` (non-empty string), `role` (canonical, case-exact), and
`status` (see mapping below). `blocked_by`, when present, must be a
list of non-empty strings. Known producer fields (`title`,
`priority`, `target_files`, `event_id`, ...) are accepted and
dropped; an unknown field (e.g. the typo `blockedby`) fails closed.
Duplicate `work_key` within one source or across approved/next fails
closed — never last-wins.

## Status mapping

Explicit and total; an unmapped status fails closed. Readiness is
never inferred from `title`, `priority`, or an empty `blocked_by` —
in particular `approved`/`queued`/`pending` work is **not** ready
until a producer explicitly marks it `ready`.

| Source status | Snapshot status |
|---|---|
| `ready` | `ready` |
| `approved`, `pending`, `queued`, `not_ready` | `not_ready` |
| `blocked`, `needs-help`, `blocked_by_unresolved` | `blocked` |
| `assigned`, `claimed`, `working`, `active` | `active` |
| `done`, `completed`, `complete`, `closed`, `cancelled`, `canceled` | `done` |

## Output

Exactly one JSON line. Success (exit `0`):

```json
{"errors":[],"snapshot":{"queue":[...],"roles":[...],"schema_version":1},
 "source":{"approved_count":0,"main":"0daa416","next_count":0,
           "open_prs":16,"queue_count":0,"role_count":5,
           "status_seq":1250,"updated":"2026-12-26T12:15:00+07:00"},
 "status":"ok"}
```

- `snapshot` is exactly the queue-ready audit input schema (no extra
  keys): `roles` in canonical STATUS order with `{role, state}`;
  `queue` sorted by `work_key`, items reduced to
  `{work_key, role, status, blocked_by}` with `blocked_by` sorted and
  de-duplicated (the controlled normalization the audit schema
  requires).
- `source` carries provenance the audit schema has no room for:
  approved/next/queue/role counts plus `status_seq`, `main`,
  `open_prs`, and the STATUS `updated` stamp.
- Byte-for-byte stable for the same input; no timestamp is
  self-generated. Failure is exit `2` with
  `{"status":"fail_closed","errors":[...],"snapshot":null,"source":null}`.

## Advisory wiring (Issue #315, repo-side entrypoint)

The idle-guard/Lead-audit call point lives outside this repo (Lead
hook/local audit), so this slice delivers the repo-side entrypoint
Lead calls, in advisory/read-only mode. Exact command:

```bash
python3 tools/agents/queue_snapshot/queue_snapshot.py --advisory \
  --status status.txt --approved approved.json --next next.json
```

- Same three read-only inputs and fail-closed contract as the plain
  builder: malformed STATUS/queue exits `2` with one JSON line
  (`advisory: null`), no traceback, nothing written to
  GitHub/STATUS/queue.
- On success (exit `0`) the output adds an `advisory` object:
  `mode: advisory_read_only`,
  `enforcement: none_lead_cutover_pending`, `flags`, `idle_roles`,
  `idle_without_ready_roles`, `ready_count`, `role_count`, `roles`
  (Flex counted when present anywhere in the STATUS).
- `flags` contains `idle_with_ready:<role>:<work_key>` for every
  explicitly `ready` item with empty `blocked_by` whose role is
  `idle`. An empty queue with idle roles produces no flag (no false
  alert); idle-without-ready is reported as information only.
- Flags never change the exit code and never write anything.
  Enforcement cutover (treating a flag or `fail_closed` as a
  Lead-visible incident / blocking assignment) is a Lead decision
  after QA verdict on this slice; until then this is advisory only,
  not production enforcement.

## Enforcement status

- `scope`: long_term; `owner`: Dev-Presentation.
- `enforcement`: advisory/read-only entrypoint wired repo-side
  (`--advisory`, Issue #315); enforcement cutover is still pending a
  Lead decision after QA verdict + Lead merge of this slice. Only
  then does an idle-with-ready state become machine-enforced end to
  end; until then flags are Lead-visible information, not a gate.
- QA gate: independent verdict on the exact head after DONE; the
  author does not self-merge or self-verdict.
- `expiry/review`: re-audit this contract whenever the STATUS line
  format, the approved/next queue item schema, or the audit snapshot
  schema changes; a schema change without a builder update must fail
  closed here, not silently misclassify.
- Not production enforcement, and no claim that the process/pilot/breaker
  gate has passed; `official_percent` stays `null`.
