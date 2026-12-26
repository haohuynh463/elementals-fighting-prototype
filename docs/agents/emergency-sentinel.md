# Emergency sentinel canonical distribution

The emergency sentinel script is distributed from
`tools/agents/emergency_sentinel/sentinel.py` with `manifest.json` sha256 and
byte counts. Workers fetch exact bytes from the merged main SHA named by Lead,
verify checksum before installing to `~/.elementals-sentinel/sentinel.py`, and
report BLOCKED_SYSTEM on any mismatch. Issue comments are pointers only, not
the script source. Sentinel remains an emergency latency bridge, not proof of
durable wake; pilot samples require sentinel off.

Token re-issue after zero or another token is a new assignment and wakes
again; replay of the same token without an intermediate change does not.
Wrong-type or corrupt persisted state fails closed with exit 5.
