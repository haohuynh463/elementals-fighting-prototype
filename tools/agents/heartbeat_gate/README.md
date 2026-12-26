# heartbeat_gate
Strict fail-closed, ping_within_s=120 on invalid. Owner Dev-Platform, review after QA.
Callers must pass `now` and `seen_fingerprints` (omitting either is invalid):
finite non-negative `timestamp`/`now`, age <=300s, corrupt seen fingerprints
rejected without exception, present `ttl_deadline`/`lease_expires_at` must be
finite and after `now`, unchanged progress for the same event/role rejected
even with a fresh bell. Fingerprint: `(event_id, role, progress, bell_sha)`.
