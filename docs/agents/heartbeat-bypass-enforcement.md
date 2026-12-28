# Heartbeat bypass enforcement
Enforcement point: validate_heartbeat ingest gate. Deployed wiring: not yet, residual after QA PASS merge sync. Invalid ping_within_s 120. Owner Dev-Platform expiry review 2026-12-27.
Freshness/replay are mandatory, not opt-in: missing `now`/`seen_fingerprints`,
non-finite/negative/bool/string `timestamp`/`now`, corrupt
`seen_fingerprints`, past/corrupt `ttl_deadline`/`lease_expires_at`, and
unchanged progress with a fresh bell all fail closed
(valid=false, reset=false, ping_within_s=120, no exception).
G1/G2 (Issue #259, QA FAIL exact-head 311d891): lone surrogates and
C0/DEL/C1 control characters in any string (keys, event_id, progress,
bell_sha, bell set, seen fingerprints), unknown heartbeat fields
(including fence/generation, so fence=0 fails closed), deeply nested
or wrong-typed values, non-bool replay, and path-alias event_id
(strict ASCII, no `..`/`/`/`\`/whitespace) or bell_sha (hex only)
all fail closed with no exception and no false pass.
