# Heartbeat bypass enforcement
Enforcement point: validate_heartbeat ingest gate. Deployed wiring: not yet, residual after QA PASS merge sync. Invalid ping_within_s 120. Owner Dev-Platform expiry review 2026-12-27.
Freshness/replay are mandatory, not opt-in: missing `now`/`seen_fingerprints`,
non-finite/negative/bool/string `timestamp`/`now`, corrupt
`seen_fingerprints`, past/corrupt `ttl_deadline`/`lease_expires_at`, and
unchanged progress with a fresh bell all fail closed
(valid=false, reset=false, ping_within_s=120, no exception).
