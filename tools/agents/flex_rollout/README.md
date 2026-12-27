# Flex rollout — pin/sync/canary gate

`pin_sync.py` là cổng fail-closed, zero-write cho Flex
(`flex_worker`, token `f`, bell `agent-events-flex`, hook
`elementals-flex-signal`, Sentinel `--role flex`). Nó inventory
exact path/bytes/SHA-256 của 6 file canonical, verify
`prompt-registry.json` (kèm flex `prompt_hash` khớp exact bytes),
`contract.json` parse strict và manifest emergency-sentinel
(sha256/bytes từng file), rồi báo pin còn pending ở đâu. Flex chưa
canonical/ready/canary chừng nào còn marker
`pinned_exact_bytes_pending_rollout_metadata` /
`draft-pending-registry-pin` / `pending-platform-pin` hoặc
`rollout_pin.approved_commit=null`.

```bash
python3 tools/agents/flex_rollout/pin_sync.py --root . --dry-run
python3 tools/agents/flex_rollout/pin_sync.py --root . --json
python3 tools/agents/flex_rollout/pin_sync.py --root . --require-ready
python3 tools/agents/flex_rollout/test_pin_sync.py
```

Exit: `0` inventory nhất quán (xem `sync_ready`), `2` validation
error (duplicate JSON key, thiếu/thừa field, sai type, checksum/
bytes lệch, file thiếu), `3` `--require-ready` mà pin còn pending.
`plan_sync` reject assignment sai role/token/bell/fence/target và
mọi kế hoạch sync/canary khi pin pending hoặc `approved_commit`
không khớp rollout pin; mọi reject đều zero-write. Tool không sửa
canonical, không sync, không mở canary — các bước đó là event Lead
riêng sau QA PASS + merge. Chi tiết inventory/kế hoạch:
`docs/agents/flex-pin-sync-canary.md`.
