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
  integer), `agent-status:` (`seq=<int>` plus optional `g/p/t/q/c/l`
  integer counters), optional `mode:` token. Missing, duplicated, or
  mistyped header fields fail closed; unknown header lines fail
  closed. Prose/history below the role block is ignored.
- Exactly the five canonical worker roles (`Dev-Gameplay`,
  `Dev-Presentation`, `Dev-Platform`, `Character/Content`, `QA`),
  each once. Missing, duplicated, unknown, or case-mismatched roles
  fail closed. A `Lead: state:production; ...` line is optional,
  validated, and then ignored (not part of the snapshot).
- Role line fields are `key:value` segments separated by `;`.
  Duplicate or unknown fields fail closed. Known states: `idle`,
  `assigned`, `claimed`, `working`, `blocked`, `needs-help`,
  `pickup-late`, `long-running`, `done` (`production` is Lead-only).
- An active state must carry `assigned` (`#<issue>`), `event_id`,
  `work_key`, `checkpoint`, and `deadline` (ISO-8601 with timezone,
  checkpoint not after deadline). An `idle`/`done` line carrying a
  live value for `assigned`/`event_id`/`work_key`/`checkpoint`/
  `deadline`/`head` fails closed (the literal `none` is accepted as
  "nothing held"). Per-role `main`/`open_prs` stamps, when present,
  must agree with the header.

### Approved/next queue JSON

Each document is either a bare list of items, or an object carrying
the list under exactly one of `queue`/`items`/`next_queue`/`next-queue`
(the shapes the existing producers emit), with optional `version`,
`status_seq`/`seq`, `main`, `generated_at`, `updated_at`,
`observations`, `surface`. Unknown top-level keys fail closed;
`status_seq`/`main` stamps, when present, must match STATUS.

Corrupt JSON, non-UTF8 bytes, duplicate JSON keys, `NaN`/`Inf`, and
huge integers (>18 digits) fail closed. Every item must carry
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

Wiring sketch (later event): Lead/idle-guard runs the builder on the
fresh STATUS body and queue files, feeds `.snapshot` to the
queue-ready audit validator, and treats `fail_closed` or an audit
`alert` as a Lead-visible incident instead of silently assuming the
queue is empty.

## Enforcement status

- `scope`: long_term; `owner`: Dev-Presentation.
- `enforcement`: advisory until wired — this slice is the builder
  plus fault-injection tests only. The enforcement point is
  Lead/idle-guard wiring after QA verdict + Lead merge of PR #257
  (audit validator) and this slice; only then does an
  idle-without-ready state become machine-detected end to end.
- QA gate: independent verdict on the exact head after DONE; the
  author does not self-merge or self-verdict.
- `expiry/review`: re-audit this contract whenever the STATUS line
  format, the approved/next queue item schema, or the audit snapshot
  schema changes; a schema change without a builder update must fail
  closed here, not silently misclassify.
- Not production wiring, and no claim that the process/pilot/breaker
  gate has passed; `official_percent` stays `null`.
