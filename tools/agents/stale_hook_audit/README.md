# stale_hook_audit

Fresh/stale/invalid classifier cho snapshot hook/watchdog, exit 0
khi `fresh`, 2 khi còn lại, `writes: 0` mọi kết quả.

Production wiring: `tools/lead_automation/watchdog_takeover.py`
gọi `classify()` trong `tick`/`run_tick` khi có
`stale_hook_snapshot`, và CLI `tick --stale-hook-snapshot <file>`
parse strict bằng `parse_snapshot_text()` (duplicate key/NaN/deep/
huge bị reject) trước khi chạm state. Stale/invalid chặn tick
fail-closed zero-write (`stale_hook_gate_blocked`), chỉ `fresh`
mới chạy ping/escalate/takeover. Chi tiết schema/contract:
`docs/agents/stale-hook-audit.md`.

```bash
python3 tools/agents/stale_hook_audit/validate_stale_hook_audit.py --input snapshot.json
python3 tools/agents/stale_hook_audit/test_validate_stale_hook_audit.py
python3 tools/lead_automation/watchdog_takeover.py simulate stale_hook_gate
```
