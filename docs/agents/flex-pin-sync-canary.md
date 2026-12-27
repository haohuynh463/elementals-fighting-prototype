# Flex pin / sync / canary — trạng thái và cổng fail-closed

Issue #259, event `platform-flex-pin-sync-canary-20261227-1736`;
fix QA FAIL PR #301 exact-head `75c5b18a` (7 nhóm fail-open,
comment 8121766383) ở event `platform-fix-pr301-qa-fail-20261227-2110`;
cập nhật pin-fix event `platform-flex-pin-fix-pr-20261228-0103`
trên main `25518ee` (PR #305 merge, QA PASS 8126877789).
Flex **chưa** canonical/ready/canary. Tài liệu này ghi inventory
canonical, chỗ pin còn pending, và cổng kiểm tra
`tools/agents/flex_rollout/pin_sync.py` (zero-write, fail-closed).
Pin thật, sync exact-bytes và canary là các event Lead riêng sau
QA PASS exact-head + Lead merge; không tự verdict/merge, không ghi
secret/token.

## Inventory canonical (đối chiếu main `25518ee`)

SHA-256 tính từ exact bytes fetch qua Composio trên main
`25518eef7cd8131c424b983e42721ba34441eafd`, git blob SHA recomputed
khớp API. Manifest emergency-sentinel hiện pin **12 file**
(sentinel/test_sentinel/README, emergency-sentinel.md,
watchdog/test_watchdog, supervisor/test_supervisor,
sentinel_liveness ledger/test_ledger/README,
sentinel-liveness-ledger.md); `contract.json` blob không đổi và
`pin_sync.py --root <checkout>` verify `contract_hash` với
canonical hash (SHA-256 của `json.dumps(contract trừ
contract_hash, sort_keys=True, separators=(",", ":"),
ensure_ascii=False)` UTF-8, cùng normalization với agent
contract checker) khi chạy trên checkout/CI.

| Path | Bytes | Blob | SHA-256 |
|---|---:|---|---|
| `docs/agents/prompts/flex-worker.md` | 8237 | `1442c7c41adc64112564a9e5487431c0ce9418c5` | `f41a5173e53d33540555a7b70d50fa424262964c735a30354e3e4b869b90dd43` |
| `docs/agents/prompt-registry.json` | 7979 | `e8d3fa8d06d41406d57400e46d2ef79fd6a2efe9` | `c7fa673922748a07f1790200d8388a449c732da13f52db56c8ce9a849713e382` |
| `docs/agents/contract.json` | 29507 | `f71700a123e0007cb0c3ad9d2fa39601a265e9a4` | `0e044598baa444f08068b4b43060e320e0eada888ab9425f6d14f7352f821454` (file bytes); registry `contract_hash=sha256:9e7a82f268969a90cc348c06496a4930c9ea10d9e26aaeb96990cfec6afe1118` (canonical hash, đã verify khớp) |
| `tools/agents/emergency_sentinel/manifest.json` | 2319 | `9b8b53f4301bd2e02b4ef3a088bb1546a940c4a8` | `9424c7d762c9053f2461498143fcc04976516be96830b43c3b152bef8d1d4d63` |
| `docs/agents/canonical-helper.md` | 8485 | `ec83d3c07ef5a3c5378d12547d5c5ccd796e71bc` | `47266f451a9d5fce6c459993f03d46e9a72ff4eb8a245834cd5cece3bcca3242` |
| `docs/agents/emergency-sentinel.md` | 4059 | `c2226da91b7fa0c663539dc966c4976bf697f41e` | `26bd76fddc1d4c531525ace327f9c8a95dffc1a1739009b56cbf9e1c6aed446a` |

Registry: `registry_version=1.3.0`, `helper_version=1.2.0`,
`contract_version=1.3.0`, 7 roles gồm `flex_worker`.
`flex_worker.prompt_hash` khớp exact bytes flex prompt ở trên
(hash LF-normalized theo `hash_algorithm` trong registry).
Manifest emergency-sentinel pin 12 file kèm sha256/bytes;
`pin_sync.py` verify từng entry với bytes thật (12/12 khớp trên
main `25518ee`, gồm `emergency_sentinel/README.md` 19116 bytes
sha256 `d4d38b91ac9aa41f72db2c0e721f83cb9cfd7ec12f77669b06dbef06ba92afa2`).

Manifest stale root-cause (BLOCKED 8126652599: README manifest
16858 != 16114 bytes thật, gate exit 2) đã được owner
Dev-Gameplay refresh trong PR #305 (manifest sentinel anti-flap
bytes + watchdog dedupe), QA PASS exact-head `f0834ea`
8126877789, Lead merge main `25518ee`. Gate trên main này:
`--json` exit 0 inventory nhất quán, `sync_ready=false`,
`--require-ready` exit 3 — hết stale, chỉ còn pin pending dưới
đây. Không mở PR manifest trùng; regression stale bytes/sha256
nằm trong `test_pin_sync.py`.

## Pin còn pending ở đâu

- `flex-worker.md`: `prompt_version=draft-pending-registry-pin`,
  `contract_version=pending-platform-pin`. Token `f`, bell
  `agent-events-flex`, Sentinel `--role flex`, hook
  `elementals-flex-signal` đã khai trong prompt.
- `prompt-registry.json` `flex_worker`:
  `pin_status=pinned_exact_bytes_pending_rollout_metadata`,
  `prompt_version=draft-pending-registry-pin`.
- `rollout_pin`: `status=not-rolled-out`,
  `registry_version=1.2.0` (lệch registry 1.3.0),
  `approved_commit=null`.

Chừng nào còn một marker pending, start/payload/sync/canary Flex
fail-closed. Sửa metadata flex prompt làm đổi exact bytes nên
`prompt_hash` phải re-pin trong cùng PR pin, QA verdict exact-head
mới. Pending list của gate (đã dedupe, mỗi blocker một lần):
`pin_status=pinned_exact_bytes_pending_rollout_metadata`,
`prompt_version=draft-pending-registry-pin`,
`rollout_pin.status=not-rolled-out`,
`rollout_pin.approved_commit=null`,
`rollout registry_version 1.2.0 != registry 1.3.0`,
`contract_version=pending-platform-pin`.

Exact pin diff còn thiếu nằm **ngoài** 4 target_files của event
pin-fix này (registry + flex prompt), cần event Lead riêng cấp
target_files đó: flex prompt `prompt_version` semver (Lead chốt
số) + `contract_version=1.3.0`; registry `flex_worker`
`prompt_version` khớp prompt, `pin_status=pinned`, `prompt_hash`
re-pin exact bytes mới, `bootstrap` khớp; `rollout_pin`
`registry_version=1.3.0`, `helper_version=1.2.0`,
`contract_hash` giữ `sha256:9e7a82f2...`, `status=rolled-out`,
`approved_commit` = merge SHA của PR pin (chỉ biết sau merge nên
hai bước: PR pin QA PASS + Lead merge, rồi event ghi
`approved_commit` đúng merge SHA, gate `--require-ready` exit 0
mới sync/canary).

## Cổng `pin_sync.py`

```bash
python3 tools/agents/flex_rollout/pin_sync.py --root . --dry-run
python3 tools/agents/flex_rollout/pin_sync.py --root . --require-ready
python3 tools/agents/flex_rollout/test_pin_sync.py
```

- Inventory exact path/bytes/SHA-256 6 file canonical.
- Registry/contract/manifest parse JSON strict: duplicate key,
  thiếu/thừa field (exact-keys registry/`rollout_pin`/manifest
  top-level), sai type đều reject; contract phải là object,
  reject `NaN`/`Infinity`/`-Infinity`/float tràn; registry
  `contract_hash` phải khớp contract và canonical hash của
  contract; rollout `helper_version`/`contract_hash`/
  `registry_version` lệch registry thì pending, không ready.
- Flex identity khóa: `name=Flex`, `prompt_version` canonical
  (pending marker hoặc semver) và khớp prompt file,
  `pin_status` allowlist, `bootstrap` chứa đủ
  prompt_version/prompt_hash/contract_hash/helper_version khớp
  registry; flex `prompt_hash` khớp exact bytes.
- Manifest sha256/bytes khớp file thật; path manifest tuyệt
  đối/`..`/backslash/drive/`.`/`~`/trùng đều reject; manifest và
  canonical inventory reject symlink và resolved-path ngoài root.
- `plan_sync` chỉ accept khi không còn pending và
  `approved_commit` khớp rollout pin; assignment sai
  role/token/bell, fence không phải int dương (kể cả `true`),
  `target_files` rỗng/trùng/sai type/nguy hiểm (tuyệt đối/`..`/
  backslash/drive/`.`/`~`/segment rỗng; với `root=` còn reject
  symlink/resolved-path ngoài root), thừa/thiếu field đều
  reject. State malformed (không phải object, `sync_ready`
  không phải bool thật, `rollout_pin` không phải object/thiếu
  `approved_commit`) ném `PinError`.
- Regression: `test_pin_sync.py` 25 test fixture fault-injection
  phủ 7 nhóm QA FAIL trên, pending dedupe và manifest stale
  bytes/sha256 reject, giữ zero-write.
- Tool không ghi gì cả (dry-run zero-write theo thiết kế); exit
  `0` inventory nhất quán, `2` validation error, `3`
  `--require-ready` mà pin còn pending.

## Kế hoạch sync/canary (event Lead riêng, sau pin)

1. PR pin canonical (flex prompt metadata + registry + contract
   nhất quán, re-pin `prompt_hash`/`contract_hash`) → QA PASS
   exact-head → Lead merge, ghi `approved_commit` = merge SHA,
   `rollout_pin` hết pending.
2. Sync exact-bytes từ `approved_commit` từng vai, verify
   sha256/manifest trước khi kích hoạt; Flex cuối cùng: token `f`,
   bell `agent-events-flex`, hook `elementals-flex-signal`,
   Sentinel `--role flex`, bootstrap pin khớp registry.
3. Canary một assignment active duy nhất, `target_files` rời hẳn
   vai khác, CLAIM full-schema, heartbeat tiến độ thật, DONE,
   Lead ACCEPT; đo pickup/CLAIM/DONE thật, duplicate=0, missed=0,
   `card_count_routine=0`.
4. Giữ hook 60s/cron fallback và `rollout_pin` cũ làm rollback;
   chỉ mở rộng sau canary PASS. Trước các mốc trên không tuyên bố
   Flex canonical/ready/canary.
