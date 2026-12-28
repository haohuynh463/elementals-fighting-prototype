# Flex pin / sync / canary — trạng thái và cổng fail-closed

Issue #259, event `platform-flex-pin-sync-canary-20261227-1736`;
fix QA FAIL PR #301 exact-head `75c5b18a` (7 nhóm fail-open,
comment 8121766383) ở event `platform-fix-pr301-qa-fail-20261227-2110`;
cập nhật pin-fix event `platform-flex-pin-fix-pr-20261228-0103`
trên main `25518ee` (PR #305 merge, QA PASS 8126877789);
bước 1 exact-pin event
`platform-flex-exact-pin-step1-20261228-0148` trên main
`e15cb5b` (Lead ASSIGN 8127824800): flex v3.1.0/contract 1.3.0,
registry `pin_status=pinned`, rollout chưa rolled-out;
bước 2 event `platform-flex-exact-pin-step2-20261228-0350`
(Lead ASSIGN 8130160918): QA PASS exact-head PR #308
`60dda72` (comment 8130100788), Lead squash-merge main
`cf08a3ec146cc51f2075add8886bcf109c58b15d`, ghi
`rollout_pin.status=rolled-out` +
`approved_commit=cf08a3ec146cc51f2075add8886bcf109c58b15d`.
Flex **chưa** sync/canary/kích hoạt: chỉ sau QA PASS
exact-head PR bước 2 + Lead merge mới sync/canary theo
kế hoạch dưới đây. Tài liệu này ghi inventory
canonical, chỗ pin còn pending, và cổng kiểm tra
`tools/agents/flex_rollout/pin_sync.py` (zero-write, fail-closed).
Pin thật, sync exact-bytes và canary là các event Lead riêng sau
QA PASS exact-head + Lead merge; không tự verdict/merge, không ghi
secret/token.

## Inventory canonical (base main `cf08a3e`, giá trị bước 2)

SHA-256 tính từ exact bytes fetch qua Composio trên main
`cf08a3ec146cc51f2075add8886bcf109c58b15d` cho base, và exact
bytes bước 2 trong PR này cho registry; git blob SHA
recomputed khớp API (base) / công thức blob (bước 2). Các file
canonical còn lại blob không đổi so với bước 1/main `cf08a3e`. Manifest emergency-sentinel hiện pin **12 file**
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
| `docs/agents/prompts/flex-worker.md` | 8443 | `3b16530b1ac20fe95b4a1508ae67bb6cf535d279` | `6eff4189301d5c66ee7250a89f7b99209acbbf6b7e21922f5c6a28e20bbdd9c5` |
| `docs/agents/prompt-registry.json` | 9312 | `eaf3aeb227d1aee1d2d8926c3357513197b287dd` | `83de727f065931bcb1e8058c090e14aaedffbedb1416c9b628b0aa98802c0311` |
| `docs/agents/contract.json` | 29507 | `f71700a123e0007cb0c3ad9d2fa39601a265e9a4` | `0e044598baa444f08068b4b43060e320e0eada888ab9425f6d14f7352f821454` (file bytes); registry `contract_hash=sha256:9e7a82f268969a90cc348c06496a4930c9ea10d9e26aaeb96990cfec6afe1118` (canonical hash, đã verify khớp) |
| `tools/agents/emergency_sentinel/manifest.json` | 2319 | `9b8b53f4301bd2e02b4ef3a088bb1546a940c4a8` | `9424c7d762c9053f2461498143fcc04976516be96830b43c3b152bef8d1d4d63` |
| `docs/agents/canonical-helper.md` | 8485 | `ec83d3c07ef5a3c5378d12547d5c5ccd796e71bc` | `47266f451a9d5fce6c459993f03d46e9a72ff4eb8a245834cd5cece3bcca3242` |
| `docs/agents/emergency-sentinel.md` | 4059 | `c2226da91b7fa0c663539dc966c4976bf697f41e` | `26bd76fddc1d4c531525ace327f9c8a95dffc1a1739009b56cbf9e1c6aed446a` |

Registry: `registry_version=1.3.0` (giữ nguyên, contract không
đổi), `helper_version=1.2.0`, `contract_version=1.3.0`, 7 roles
gồm `flex_worker` (`prompt_version=v3.1.0`, `pin_status=pinned`).
`flex_worker.prompt_hash` khớp exact bytes flex prompt ở
trên (hash LF-normalized theo `hash_algorithm` trong registry),
bootstrap khớp prompt_version/prompt_hash/contract_hash/
helper_version và ghi rollout bước 2
`status=rolled-out`/`approved_commit=cf08a3e...`.
Manifest emergency-sentinel pin 12 file kèm sha256/bytes;
`pin_sync.py` verify từng entry với bytes thật (12/12 khớp trên
main `25518ee`, gồm `emergency_sentinel/README.md` 19116 bytes
sha256 `d4d38b91ac9aa41f72db2c0e721f83cb9cfd7ec12f77669b06dbef06ba92afa2`).

Manifest stale root-cause (BLOCKED 8126652599: README manifest
16858 != 16114 bytes thật, gate exit 2) đã được owner
Dev-Gameplay refresh trong PR #305 (manifest sentinel anti-flap
bytes + watchdog dedupe), QA PASS exact-head `f0834ea`
8126877789, Lead merge main `25518ee`; manifest blob không đổi
trên base `e15cb5b`. Gate sau bước 1: `--json` exit 0 inventory
nhất quán, `sync_ready=false`, `--require-ready` exit 3 — chỉ
còn hai blocker rollout bước 2. Bước 2 gỡ đúng hai blocker đó
(`status=rolled-out`, `approved_commit` = merge SHA bước 1)
nên gate trên exact bytes bước 2 phải cho `sync_ready=true`,
`pending=[]`, `--require-ready` exit 0 (QA/CI verify exact-head
PR bước 2). Không mở PR manifest trùng; regression stale
bytes/sha256 nằm trong `test_pin_sync.py`.

## Pin còn pending ở đâu (sau bước 2)

- `flex-worker.md`: `prompt_version=v3.1.0`,
  `contract_version=1.3.0`. Token `f`, bell
  `agent-events-flex`, Sentinel `--role flex`, hook
  `elementals-flex-signal` đã khai trong prompt.
- `prompt-registry.json` `flex_worker`:
  `pin_status=pinned`, `prompt_version=v3.1.0`,
  `prompt_hash=sha256:6eff4189301d5c66ee7250a89f7b99209acbbf6b7e21922f5c6a28e20bbdd9c5` re-pin exact bytes bước 1,
  bootstrap khớp và ghi rollout bước 2.
- `rollout_pin`: `registry_version=1.3.0` (khớp registry),
  `helper_version=1.2.0`, `contract_hash` giữ
  `sha256:9e7a82f268969a90cc348c06496a4930c9ea10d9e26aaeb96990cfec6afe1118`,
  `status=rolled-out`,
  `approved_commit=cf08a3ec146cc51f2075add8886bcf109c58b15d`
  (merge SHA PR #308 bước 1 sau QA PASS exact-head `60dda72`).

Không còn marker rollout pending: pending list của gate trên
exact bytes bước 2 là `[]`, `sync_ready=true`,
`--require-ready` exit 0. Dù vậy bước 2 **không** tự sync/
canary/kích hoạt Flex: sync/canary chỉ sau QA PASS exact-head
PR bước 2 + Lead merge, theo event/kế hoạch Lead riêng.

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
- Regression: `test_pin_sync.py` 27 test fixture fault-injection
  phủ 7 nhóm QA FAIL trên, pending dedupe, manifest stale
  bytes/sha256 reject, trạng thái trung gian bước 1
  (pinned v3.1.0 nhưng not-rolled-out/approved_commit=null ->
  đúng hai pending, plan reject zero-write) và trạng thái
  bước 2 (rolled-out + approved_commit khớp -> pending rỗng,
  `sync_ready=true`, `--require-ready` exit 0, plan accept),
  giữ zero-write.
- Tool không ghi gì cả (dry-run zero-write theo thiết kế); exit
  `0` inventory nhất quán, `2` validation error, `3`
  `--require-ready` mà pin còn pending.

## Kế hoạch sync/canary (event Lead riêng, sau pin)

1. PR bước 1 exact-pin (flex prompt v3.1.0/contract 1.3.0 +
   registry pinned/re-pin `prompt_hash`/bootstrap, rollout
   registry/helper/contract khớp nhưng not-rolled-out/null) →
   QA PASS exact-head PR #308 `60dda72` → Lead merge main
   `cf08a3e`; PR bước 2 ghi `approved_commit=cf08a3e...` +
   `status=rolled-out`, `rollout_pin` hết pending,
   `--require-ready` exit 0 → QA PASS exact-head PR bước 2 →
   Lead merge mới sang sync/canary.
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
