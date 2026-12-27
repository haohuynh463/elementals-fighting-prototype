# Flex rollout — pin/sync/canary gate

`pin_sync.py` là cổng fail-closed, zero-write cho Flex
(`flex_worker`, token `f`, bell `agent-events-flex`, hook
`elementals-flex-signal`, Sentinel `--role flex`). Nó inventory
exact path/bytes/SHA-256 của 6 file canonical, verify
`prompt-registry.json` (kèm flex `prompt_hash` khớp exact bytes),
`contract.json` parse strict (object, reject NaN/Infinity,
`contract_hash` verify với canonical hash của contract trừ chính
field đó: SHA-256 của `json.dumps(..., sort_keys=True,
separators=(",", ":"), ensure_ascii=False)` UTF-8, cùng
normalization với agent contract checker) và manifest
emergency-sentinel (sha256/bytes từng file), rồi báo pin còn
pending ở đâu. Registry/`rollout_pin`/manifest exact-keys;
rollout `helper_version`/`contract_hash`/`registry_version` lệch
registry thì pending (không ready); Flex `name`/`prompt_version`/
`pin_status`/`bootstrap` khóa canonical/allowlist và
`prompt_version` đối chiếu prompt file; manifest + canonical
inventory reject symlink/resolved-path ngoài root. Pin bước 1
(Issue #259 event `platform-flex-exact-pin-step1-20261228-0148`):
flex prompt `prompt_version=v3.1.0`/`contract_version=1.3.0`,
registry `pin_status=pinned` + `prompt_hash` khớp exact bytes,
`rollout_pin.registry_version=1.3.0` khớp registry. Flex vẫn
chưa canonical/ready/canary chừng nào `rollout_pin.status`
chưa `rolled-out` hoặc `approved_commit=null` (bước 2 ghi merge
SHA của PR pin bước 1 sau QA PASS + Lead merge, gate
`--require-ready` exit 0 mới sync/canary); marker pending cũ
(`pinned_exact_bytes_pending_rollout_metadata` /
`draft-pending-registry-pin` / `pending-platform-pin`) vẫn bị
gate báo pending nếu xuất hiện lại (rollback).

```bash
python3 tools/agents/flex_rollout/pin_sync.py --root . --dry-run
python3 tools/agents/flex_rollout/pin_sync.py --root . --json
python3 tools/agents/flex_rollout/pin_sync.py --root . --require-ready
python3 tools/agents/flex_rollout/test_pin_sync.py
```

Exit: `0` inventory nhất quán (xem `sync_ready`), `2` validation
error (duplicate JSON key, thiếu/thừa field, sai type, checksum/
bytes lệch, file thiếu), `3` `--require-ready` mà pin còn pending.
Pending list đã dedupe (registry + prompt file cùng báo
`prompt_version` pending chỉ liệt kê một lần); manifest stale
bytes/sha256 so với exact bytes (lớp lỗi 16858 != 16114 ở
BLOCKED 8126652599, đã refresh bởi owner Gameplay PR #305 merge
main `25518ee`, manifest 12/12 khớp) bị reject exit 2, không
bao giờ `sync_ready` từ manifest stale. `plan_sync` reject
assignment sai role/token/bell/fence/target
(target tuyệt đối/`..`/backslash/drive/`.`/`~`/segment rỗng, và
khi truyền `root=` thì symlink/resolved-path ngoài root) và mọi
kế hoạch sync/canary khi pin pending hoặc `approved_commit`
không khớp rollout pin; state malformed (không phải object,
`sync_ready` không phải bool thật, thiếu `rollout_pin`/
`approved_commit`) ném `PinError`, không crash ngoài contract;
mọi reject đều zero-write. Tool không sửa
canonical, không sync, không mở canary — các bước đó là event Lead
riêng sau QA PASS + merge. Chi tiết inventory/kế hoạch:
`docs/agents/flex-pin-sync-canary.md`.
