# Reconcile loop — event là chuông, GitHub là sự thật

Issue #259, event `platform-reconcile-loop-event-bell-20261227-0218`.
Code: `tools/lead_automation/reconcile_loop.py` ·
Caller production: `tools/lead_automation/reconcile_caller.py` ·
Adapter fetcher/executor: `tools/lead_automation/reconcile_adapter.py` ·
Test: `tools/lead_automation/test_reconcile_loop.py` (39) +
`tools/lead_automation/test_reconcile_caller.py` (20) +
`tools/lead_automation/test_reconcile_adapter.py` (9).

## Nguyên tắc

Webhook / Sentinel / hook 60s / cron chỉ là **chuông đánh thức một
lượt đối soát** (reconcile). Chuông không mang quyết định. Mỗi lượt:

1. Đọc tươi trạng thái mong muốn (desired): STATUS #15 + expectation
   registry (assignment: `event_id`, `role`, `work_key`, `fence`,
   `assigned_at`, `checkpoint`, `deadline`).
2. Đọc tươi trạng thái thực tế (actual): trace trên Issue #259
   (CLAIM/HEARTBEAT/DONE/BLOCKED) + PR/CI liên quan.
3. Tính desired-vs-actual bằng chương trình thường
   (`reconcile(snapshot, ledger)`), chỉ phát action idempotent.
4. Caller (`lead_automation.py`/watchdog) thực thi action qua đường
   comment/bell canonical và lưu ledger. Module này không I/O,
   không tự đọc đồng hồ, không tự post.

## Action idempotent

Mỗi action có khóa ổn định
`work_key|event_id|kind|fence=<n>|bucket=<deadline-bucket>`.
Ledger các khóa đã phát do caller lưu bền; lượt đối soát lặp lại
(chuông trùng, hai lượt chạy đồng thời cùng ledger) bị suppress,
không giao trùng, không ping trùng, không complete/takeover sai.

| Tình trạng actual | Action | Wake AI? |
|---|---|---|
| Chưa CLAIM, trong 60s ACK | `assign` | có |
| Chưa CLAIM, quá 60s | `ping_ack` | có |
| Đã CLAIM, heartbeat tươi | *(no-op)* | **không** |
| Đã CLAIM, im lặng >300s | `ping_heartbeat` (bucket = hạn heartbeat) | có |
| Quá deadline, heartbeat tươi | `ping_overdue` | có |
| Quá deadline + heartbeat cũ / chưa CLAIM | `takeover_candidate` (`next_fence = fence+1`) | có |
| BLOCKED | `escalate_blocked` (một lần mỗi BLOCKED) | có |
| DONE + CI xanh (hoặc không có PR) | `complete` (một lần) | không |
| DONE nhưng CI đỏ/pending | `hold_complete` | có |
| STATUS cũ hơn assignment | `refresh_status`, giữ complete/takeover | không |
| Fetch lỗi/partial, record malformed | `fetch_blocked`, không quyết định nào khác | không |

Mọi assignment chưa terminal đều có deadline + action xác định ở
mỗi mốc thời gian: không có trạng thái kẹt im lặng. No-op do chương
trình thường quyết, không wake AI.

## Fail-closed

- Fetch GitHub lỗi hoặc partial (thiếu trang comment, 403/429…),
  hoặc bất kỳ assignment/trace/PR record malformed (không phải object,
  thiếu trường, timestamp không parse được, kind lạ): chỉ phát
  `fetch_blocked` (bucket theo fingerprint lỗi, lỗi mới báo một lần),
  tuyệt đối không assign/ping/complete/takeover trên dữ liệu thiếu.
  Validate kiểu chặt (QA FAIL PR #277 exact-head `d8fae16`):
  `event_id`/`role`/`work_key`/`kind`/`ci` phải là string không rỗng
  (list/dict unhashable không crash `TypeError`), `fence` là int
  không phải bool (`fence=True` bị từ chối), `fetch.ok`/`partial`
  phải là bool thật (string `"false"` không fail-open thành ping),
  `fetch.errors` là list string, `assignments`/`traces`/`prs` là
  list, và ledger phải là iterable các string key (ledger string
  không bị nuốt thành set ký tự, ledger mixed/int/dict -> 
  `fetch_blocked`). Parser `parse_traces`/`parse_status_lines` với
  body không phải string thì bỏ qua, không crash.
- Trace timestamp **trước** `assigned_at` (stale replay, hoặc trace
  đến feed trước ASSIGN): bỏ qua, không complete.
- Trace timestamp **tương lai xa** hơn `now + MAX_CLOCK_SKEW_S`
  (120 giây, residual QA PR #277): bỏ qua
  (`future_traces_ignored`), không tính là heartbeat tươi và DONE
  tương lai không complete. STATUS `updated` tương lai xa cũng bị
  coi là stale, giữ complete/takeover. Thứ tự feed không
  có ý nghĩa; trace được dedupe theo
  `(event_id, role, kind, comment_id)` và sắp xếp theo timestamp.
- Trace sai `fence` (vòng cũ sau takeover): bỏ qua.
- STATUS cũ hơn assignment: không complete/takeover dựa trên STATUS
  cũ; phát `refresh_status`.
- DONE kèm PR CI chưa xanh: `hold_complete`, không complete sai.
- Parser trace chỉ nhận trace worker có `event_id` cấu trúc (dòng
  `event_id:` hoặc dạng ngắn ACK+CLAIM/HEARTBEAT inline mà helper
  canonical cũng dedupe); Lead ping nhắc `event_id` không phải trace.

## Fault-injection (test)

`test_reconcile_loop.py` phủ: mất chuông (lượt định kỳ vẫn ping,
`missed_action=0`), chuông trùng (suppress + no-op), trace đảo thứ
tự, trace trùng, stale replay DONE trước ASSIGN, trace sai fence,
STATUS cũ hơn assignment, DONE+CI đỏ/xanh, BLOCKED escalate một lần,
takeover chỉ khi quá deadline **và** heartbeat cũ (heartbeat tươi
chỉ ping), hai lượt reconcile đồng thời dùng chung ledger, fetch
lỗi/partial/malformed fail-closed (kể cả malformed wrong-type: `event_id` list ở PR/trace, ledger mixed/int/string, body parser non-string, `fetch.ok` string, `fence=True`, replay malformed idempotent không ping/complete trùng), và quét timeline không kẹt im lặng.

## Đo overhead

Mỗi lượt trả `metrics`: `wakes`, `reconcile_noop`,
`duplicate_suppressed`, `duplicate_traces_suppressed`,
`stale_traces_ignored`, `missed_action`, `wake_ai`, `actions`,
`elapsed_ms` (caller đo), `token_proxy` (= số action phải wake AI;
no-op = 0 token). `run_bells(bells, snapshots, ledger)` là harness
đo trên chuỗi chuông/snapshot: chuông bị mất/trùng/đảo không đổi kết
quả action, chỉ đổi số lượt no-op/suppressed.

## Production caller

`reconcile_caller.py` (event
`platform-wire-reconcile-caller-main8d9bd27-20261227-0800`) wire
controller vào trạng thái thật: `fetcher()` đọc tươi STATUS #15 +
comments Issue #259 + expectation registry + PR/CI qua kênh đã xác
nhận của Lead runtime (Composio MCP), caller chặn STATUS `seq`
regression (stale replay -> `fetch_blocked`, không quyết định),
`reconcile()` tính action idempotent, `executor(action)` thực thi
qua đường comment/bell canonical, ledger + `last_status_seq` persist
atomic (tmp+replace) **sau mỗi action thực thi thành công** nên crash
giữa lượt chỉ retry phần chưa chạy, không trùng/không mất action.
State hỏng thì dừng an toàn (fail-safe), không thực thi gì. CLI stdin/stdout JSON là
ranh giới watchdog/cron; thư viện `run_once(fetcher, executor,
ledger_path)` là đường production. Fault-injection caller phủ:
duplicate event, stale STATUS seq, future timestamp, CI
pending/stranger DONE hold, wrong role/fence, executor crash,
corrupt ledger, fetch failure.

Hai bảo đảm bổ sung theo QA FAIL PR #279 exact-head `c034c95`
(8109625522): (1) `last_status_seq` monotonic — không bao giờ bị
hạ/xóa bởi một lượt fetch hỏng: `status_body` phải là string có
`agent-status seq=`, `comments`/`assignments`/`prs` phải là list,
fetcher trả non-object hoặc fetch failure/missing-seq đều
`fetch_blocked` và giữ nguyên mốc seq đã lưu, nên stale replay sau
đó (seq thấp hơn + DONE) vẫn bị chặn, không complete/ping;
`save_state` cũng tự giữ mốc cao hơn đã persist. (2) CLI là
**emit-only**: chỉ persist `last_status_seq` monotonic, không ghi
action key đã phát vào ledger trước khi executor chạy — watchdog
crash sau khi CLI in action thì lượt sau phát lại action chưa chạy
(không mất vĩnh viễn); chỉ key được xác nhận bằng
`--confirm-executed <key>` sau khi thực thi mới vào ledger và bị
suppress ở lượt sau. Watchdog muốn execute+persist nguyên tử trong
một lượt thì dùng `run_once`.

**Serialization/concurrent contract** (canary defect `8116052133`,
UNBLOCK `8116135239`; QA FAIL PR #298 `8117168740`): `run_once` giữ
flock liên tiến trình trên `<ledger>.lock` quanh **toàn bộ** lượt
fetch/reconcile/execute/save và đọc lại state+ledger bên trong
lock, nên chuông concurrent (Sentinel + hook 60s + cron) serialize:
lượt chờ thấy ledger của lượt thắng và không execute trùng. Lock
lỗi/timeout (mặc định 30 giây, `lock_timeout_s`) fail-closed
`CallerError`, executed=0, không post thật; `lock_timeout_s` phải
là int/float hữu hạn trong `[0, 3600]` giây hoặc đúng `-1`
(sentinel: một lần thử non-blocking, như `0`) — string/`None`/bool/
NaN/Infinity/âm khác/huge đều `CallerError` trước khi chạy. CLI
`--confirm-executed`/emit dùng cùng lock; confirm key rỗng/
whitespace bị reject zero-write. `save_state` công khai tự giữ
cùng pass lock khi ghi (đường `run_once`/CLI đã giữ lock dùng bản
unlocked nội bộ, không tự deadlock), ghi tmp duy nhất theo
process/thread + fsync + atomic replace, ledger monotonic không
mất key khi save concurrent trực tiếp. Trước khi ghi,
`save_state` strict-validate: ledger phải là iterable string
không rỗng (reject str/bytes/dict/int/`None`/phần tử wrong-type/
rỗng/whitespace), `last_status_seq` phải `None` hoặc int thật
trong `[0, 2^63-1]` (reject bool/float/str/âm/NaN/Infinity/huge);
malformed -> `CallerError` zero-write, state cũ giữ nguyên exact
bytes và vẫn `load_state` được, không tự đầu độc state. CLI
`--dry-run` tuyệt đối zero-write (không lock/state/ledger/tmp) và
tổ hợp `--dry-run --confirm-executed` bị reject zero-write.
Regression: 4 thread (lặp 5 vòng) và 4 process cùng
state/ledger/tail executed đúng 1, crash=0; lock timeout/malformed
fail-closed; 8 thread × 20 key save concurrent đủ 160/160 key và
8/8 key seq khác nhau (seq cuối = max) qua nhiều vòng, tmp thừa=0;
dry-run/malformed-save/confirm-rỗng zero-write. Residual còn lại: crash
sau khi executor đã post nhưng trước khi ledger save vẫn có thể
phát lại action ở lượt sau — marker-dedupe của executor canonical
là lớp phòng thủ thứ hai ở ranh giới đó, chưa tuyên bố
production-closed cho tới QA verdict exact-head + merge + sync
deployed + re-canary từng vai.

## Fetcher/executor adapter thật

`reconcile_adapter.py` (event
`platform-reconcile-fetcher-executor-main406c5a8-20261227-1012`)
đóng residual QA PASS PR #279 (8110465962) + postmerge
(8110608467):

- **Fetcher** qua Composio MCP (kênh Lead runtime đã xác nhận):
  STATUS #15, đuôi comments Issue #259 (trang nhỏ 5, cửa sổ mặc
  định 100 comment mới nhất; payload `data_preview` bị cắt thì từ
  chối, không quyết định trên dữ liệu partial), PR đang mở +
  check-runs của PR nhắc `event_id` đang assigned. Assignment lấy
  từ dòng vai trò STATUS (`state:assigned`/`working`, gồm
  `Character/Content`); `assigned_at` lấy từ expectation registry
  nếu có, không thì từ comment ASSIGN của Lead trong cửa sổ
  comment — thiếu cả hai thì pass partial/`fetch_blocked`, không
  đoán `assigned_at` từ `updated` của STATUS.
- **Fail-closed siết chặt**: `comments`/`assignments`/`prs` phải
  là list hiện diện (`None`/vắng mặt không phải rỗng/ok),
  `traces=None` chặn (vắng mặt thì suy từ comments), record
  `fetch` vắng mặt/`None` chặn — không còn mặc định absent/ok.
  README caller test count sửa 12 -> 15 theo suite thật.
- **Executor canonical**: `fetch_blocked` là bookkeeping, không
  post comment (không spam #259 khi fetch hỏng); action còn lại
  post một comment Lead trên #259 mang marker
  `reconcile-action-key: <key>`, quét đuôi comment tươi trước khi
  post nên crash sau post/trước persist ledger retry thành
  no-op post, không trùng/không mất; bell canonical (callable
  Lead runtime) chạy sau comment, bell lỗi thì key chưa vào
  ledger và retry chạy lại bell trong khi marker chặn comment
  thứ hai. CLI adapter giữ emit-only mặc định +
  `--confirm-executed`; `--execute` là một lượt
  execute-then-persist qua `run_once`; `--dry-run` không persist.
- Fault-injection adapter phủ: map STATUS/registry/PR-CI,
  transport failure partial fail-closed, thiếu `assigned_at`
  partial, executor marker dedupe, `fetch_blocked` không post,
  crash sau post (bell lỗi) retry không duplicate/không mất.
- **Malformed fail-closed (QA FAIL PR #281 `bb1cea9` F1-F3)**:
  PR record `head` không phải object / `head.sha` không phải
  string / `title`/`body` không phải string-or-None, registry
  record/field sai type, và comment đuôi không phải object hoặc
  `body` không phải string (int/dict/list/None) đều làm fetch
  partial -> `fetch_blocked` kèm evidence trước executor, không
  exception thoát `run_once`/fetcher; caller cũng chặn comment
  record/body sai type ở ranh giới snapshot. Executor chỉ tính
  đã post khi response create-comment có comment `id` kiểm
  chứng được (int dương, hoặc nested `comment`/`data` cùng quy
  tắc); `[]`/`{}`/thiếu id/id sai type thì raise, key không vào
  ledger, retry response hợp lệ post đúng một lần.

## Residual

Adapter đã wiring ở mức module + CLI; việc gắn vào vòng watchdog
đang chạy của Lead (lịch chạy, bật `--execute`, bell runtime) cần
QA verdict exact-head của PR này rồi Lead bật trong runtime của
Lead. Chưa tuyên bố production-closed, `official_percent` vẫn
null/NOT_PUBLISHABLE, không merge PR #200.
