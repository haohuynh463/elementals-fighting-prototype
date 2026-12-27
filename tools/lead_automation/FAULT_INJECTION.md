# Fault-injection / state-machine simulator cho assignment

Issue #141, event `gameplay-fault-injection-state-machine-20261225-1606`
(ASSIGN Lead `8061824118`, 25/12/2026). Module: `fault_injection.py`,
test: `test_fault_injection.py` (cùng thư mục).

## Vấn đề

Worker im lặng sau ASSIGN/CLAIM (ca thật: QA CLAIM PR #210 rồi im lặng,
ping nhiều lần không phản hồi) mà hệ thống không phân loại được đoạn lỗi,
vì một số trạng thái assignment không có deadline và không có hành động
coordinator xác định — chúng treo im lặng tới khi người phát hiện.

## Hợp đồng

- Mọi trạng thái không-terminal (`assigned`, `claimed`, `working`) có
  deadline theo giai đoạn (`Deadlines`: ACK/CLAIM 60s, heartbeat 900s,
  checkpoint 4500s, DONE tuyệt đối 14400s) và hành động coordinator xác
  định khi quá hạn. Không trạng thái nào quá hạn mà hành động là "chờ im".
- Coordinator ping tối đa 2 lần cho mỗi giai đoạn quá hạn (cách nhau
  `ping_interval_s`), rồi escalate Lead/Hào. Không chờ Lead AI/người
  phát hiện.
- Lượt chạy kết thúc không có DONE/BLOCKED/HANDOFF sinh incident ngay,
  phân loại theo giai đoạn chết (`run_ended_without_terminal_report`,
  `blocked_not_reported`); incident là kết cục terminal của coordinator,
  ghi một lần, không lặp mỗi tick.
- Trace trùng (`claim`/`done`/`blocked` cùng `event_id`) bị suppress và
  đếm, không hành động lại. STATUS stale quá `status_stale_s` buộc
  reconcile trước khi tin tuổi giai đoạn. Trace đến trễ được đúng một
  cửa sổ grace có giới hạn (`trace_lag_grace_s`), sau đó thang
  ping/escalate chạy bình thường.
- Trace mới hợp lệ reset thang ping của giai đoạn đó. Deadline DONE tuyệt
  đối chặn cả worker vẫn heartbeat đều nhưng không bao giờ DONE.

## Fault-injection

`simulate(fault)` phát lại từng fault trên đồng hồ ảo và trả timeline hành
động chính xác: `worker_forgets_ack_claim`, `worker_forgets_heartbeat`,
`worker_forgets_done`, `duplicate_trace`, `stale_status`,
`trace_ingest_lag`, `ping_does_not_wake`, `run_ends_midway`,
`blocked_not_reported`, và ca dương `none`. Mọi fault kết thúc ở trạng
thái terminal hoặc escalate/incident — không fault nào kết thúc bằng im
lặng.

`verify_matrix()` liệt kê exhaustive mọi tổ hợp
state × fault × ping_count (7 × 10 × 4 = 280 tổ hợp) và chứng minh: mọi
tổ hợp quá hạn đều có hành động xác định, trạng thái terminal không bao
giờ hành động, ping cạn thì escalate, mọi trạng thái active đều có
deadline.

## Chạy

```bash
python3 tools/lead_automation/fault_injection.py --matrix
python3 tools/lead_automation/fault_injection.py --simulate ping_does_not_wake
python3 tools/lead_automation/fault_injection.py --benchmark
python3 tools/lead_automation/test_fault_injection.py
```

Overhead đo local khi viết: tick coordinator trên 200 assignment median
0.599 ms, max 0.904 ms (50 rounds) — `measure_overhead()` đo lại được.

## Giới hạn

Đây là simulator/spec thuần (không I/O): không đăng comment, không rung
chuông, không đánh thức worker. Lớp ép phía coordinator nằm ở mục
"Coordinator takeover wiring" bên dưới; observability của Dev-Platform
là slice riêng. Chưa QA PASS + merge + sync thì không tuyên bố lớp
incident treo-im-lặng đã đóng.

## Coordinator takeover wiring (PR sau #211)

Issue #141, event `gameplay-coordinator-takeover-wiring-20261225-1725`
(ASSIGN Lead `8063417300`, 25/12/2026). Module:
`coordinator_takeover.py`, test: `test_coordinator_takeover.py`.

`fault_injection.py` ở trên là simulator/spec thuần: nó quyết định
coordinator *nên* làm gì nhưng không có gì trong đường chạy ép buộc.
`coordinator_takeover.Coordinator` là điểm ép phía coordinator:

- Registry assignment theo `event_id`, mỗi assignment giữ một `fence`
  token tăng đơn điệu. Mọi trace của worker (ACK/CLAIM/heartbeat/
  checkpoint/DONE/BLOCKED/HANDOFF) phải trình đúng fence hiện tại mới
  được nhận; fence cũ (lượt đã bị takeover quay lại), fence tương lai,
  sai owner, kind lạ, trace cho assignment đã terminal đều bị từ chối
  tại nguồn, không sửa state. Duplicate trace/đăng ký trùng bị suppress
  và đếm.
- Mỗi `tick(now)` chạy thang quyết định của PR #211: quá hạn
  ACK/CLAIM/heartbeat — và checkpoint bị lỡ dù heartbeat vẫn đều
  (thang checkpoint riêng, heartbeat không reset được) — ping tối đa 2
  lần cách nhau `ping_interval_s`; cạn ping thì escalate Lead đồng thời
  takeover: `fence += 1`, assignment reset về `assigned` cho lượt thay
  thế với deadline ACK/CLAIM mới. Lượt thay thế cũng im lặng thì thang
  lặp lại, fence tiếp tục tăng, mỗi chu kỳ một escalation — không chu
  kỳ nào kết thúc bằng im lặng.
- STATUS stale quá `status_stale_s`: tick chỉ phát
  `reconcile_stale_status`, chặn ping/takeover trong tick đó, không tin
  tuổi giai đoạn từ snapshot cũ. Lượt kết thúc không có
  DONE/BLOCKED/HANDOFF sinh một incident rồi takeover fence+1 như trên.
- Registry serialize/deserialize JSON (`to_dict`/`from_dict`) gồm cả
  fence và bộ đếm, nên coordinator restart không làm lượt cũ hết bị
  fence chặn.

Fault-injection: `simulate(scenario)` phát lại `healthy`,
`claim_dies`, `ping_does_not_wake`, `stale_fence_returns`,
`duplicate_trace`, `stale_status`, `checkpoint_missed`,
`run_ends_midway` trên đồng hồ ảo; mọi ca fault kết thúc ở
escalate+takeover hoặc trace fence cũ bị từ chối.

```bash
python3 tools/lead_automation/coordinator_takeover.py --simulate stale_fence_returns
python3 tools/lead_automation/coordinator_takeover.py --benchmark
python3 tools/lead_automation/test_coordinator_takeover.py
```

Overhead đo local khi viết: tick coordinator trên 200 assignment
median 1.146 ms, max 2.283 ms (50 rounds) — `measure_overhead()` đo
lại được.

Giới hạn còn lại: đây là lõi coordinator để vòng watchdog/Lead gọi;
bản thân module không đăng comment, không rung chuông, không đánh thức
worker, và không sửa `tools/agent_observability` hay incident gate
(slice riêng). Chưa QA PASS + merge + sync + production evidence thì
không tuyên bố wiring đã đóng ở production.

## Watchdog production wiring/sync (sau PR #214)

Issue #141, event `gameplay-watchdog-takeover-production-20261225-1809`
(ASSIGN Lead `8064323917`, 25/12/2026). Module:
`watchdog_takeover.py`, test: `test_coordinator_takeover.py`
(`WatchdogProductionTest`).

PR #214 merge lõi coordinator nhưng chưa ai gọi trong đường chạy.
`watchdog_takeover.WatchdogTakeover` là entrypoint production mà hook
watchdog 60 giây của Lead gọi cạnh `watchdog.py`:

```bash
python3 tools/lead_automation/watchdog_takeover.py tick \
  --state <deployed-state.json> --events <events.json> \
  --now <epoch> --status-updated-at <epoch>
python3 tools/lead_automation/watchdog_takeover.py simulate all
python3 tools/lead_automation/watchdog_takeover.py benchmark
python3 tools/lead_automation/watchdog_takeover.py sync \
  --manifest <manifest.json> --source-dir <repo-checkout> \
  --deployed-dir <deployed-dir> [--apply]
```

Hợp đồng production:

- Ingest idempotent theo `trace_id`: record trùng (duplicate
  CLAIM/PR/trace) bị suppress và đếm, không hành động hai lần;
  duplicate ở tầng coordinator vẫn bị chặn như cũ.
- Heartbeat rỗng (không có `progress`/`next_step`) bị từ chối tại
  nguồn `reject_empty_heartbeat`, không reset thang ping.
- Record `run_ended` (kết thúc không DONE/BLOCKED/HANDOFF) sinh đúng
  một incident rồi escalate + takeover fence+1 ở tick kế tiếp.
- STATUS stale chỉ reconcile: giữ nguyên expectation, không xóa hay
  tạo lại event đã DONE, chặn ping/takeover tới khi có snapshot tươi.
- Action phát ra được dedupe theo khóa bền
  (event/action/fence/ping_count/new_fence): hook retry cùng tick
  không ping/escalate trùng. State (gồm fence) lưu atomic
  (temp + replace) sau mỗi tick; restart không hồi sinh lượt cũ.
- Sync deployed exact-bytes: manifest checksum
  (repo_path/local_name/sha256), dry-run mặc định không ghi gì;
  `--apply` kiểm mọi hash nguồn trước khi ghi, backup `.bak-<UTC>`,
  replace atomic, verify lại sau ghi, rollback từ backup khi lỗi.
  Nguồn lệch hash chặn toàn bộ sync — không sync dở dang rồi tuyên bố
  production.

Fault-injection trên đường production (`simulate_production`):
`dead_claim`, `ping_no_wake`, `duplicate_claim_pr`, `stale_status`,
`empty_heartbeat`, `end_without_terminal`, `stale_fence_returns` —
mọi ca kết thúc ở takeover fence+1, terminal DONE, hoặc trace fence cũ
bị từ chối; không ca nào im lặng.

Giới hạn còn lại: adapter phát action record cho hook/Lead hành động
(ping/escalate/takeover), tự nó không đăng comment/rung chuông.
`watchdog.py` (107300 byte) không sửa trong slice này; Lead thêm một
lời gọi `watchdog_takeover.py tick` vào hook 60 giây và thêm file vào
canonical manifest deployed (ngoài target_files của slice) thì wiring
production mới đóng hoàn toàn, kèm QA PASS + merge + sync từng vai.

## Trace-ingest Issue + PR comments + duplicate fence (25/12/2026)

Event `gameplay-trace-ingest-pr-comments-duplicate-fence-20261225-1853`
sửa gốc hai lỗi: Lead poll chỉ đọc Issue #141 nên bỏ sót CLAIM/PASS
trên PR #214 và ping/escalate giả; QA lượt trùng vẫn đăng verdict sau
winner ping (PR #217/#218).

- `WatchdogTakeover.ingest_comment(comment, source)` với
  `source` là `issue` hoặc `pr`: parse marker dòng đầu
  (CLAIM/HEARTBEAT/DONE/BLOCKED/ACK/PASS/FAIL/ASSIGN) +
  `event_id`/`work_key`/`exact-head`/`fence` trong body thành record;
  comment không có `event_id`/marker không phải trace, bị từ chối
  `reject_not_a_trace`, không đoán.
- Idempotent theo `comment_id` xuyên nguồn và `trace_id`: cùng
  comment xuất hiện ở cả Issue lẫn PR, hoặc poll lặp/out-of-order,
  chỉ xử lý một lần (`suppress_duplicate`); CLAIM/verdict sớm nhất
  theo `at` thắng, trace bị thay thế tính là duplicate.
- Duplicate fence: CLAIM đầu thắng; CLAIM trùng, DONE của lượt thua
  và verdict sau verdict chính thức bị classify
  `duplicate_non_official`, đếm `duplicate_attempts` +
  `duplicate_sources` (`<source>:<comment_id>`), không complete
  expectation, không mở đường merge. Verdict chính thức đầu tiên
  (winner) ghi `verdict_official`; PASS mới complete expectation.
- Verdict sai head bị `reject_wrong_head`, sai `work_key` bị
  `reject_wrong_event`; cả hai không complete expectation.
  Fail-closed (QA FAIL PR #219 comment `8066063684`, event
  `gameplay-fix-pr219-verdict-fence-failclosed-20261225-1931`): khi
  assignment đã có expected head/`work_key` mà verdict thiếu head
  (`verdict_head_missing`) hoặc thiếu `work_key`
  (`verdict_work_key_missing`) cũng bị reject như lệch giá trị —
  không `verdict_official`, không complete expectation, không mở
  đường merge. Negative test riêng cho thiếu head, thiếu `work_key`
  và thiếu cả hai trong `TraceIngestDuplicateFenceTest`.
- False-ping guard: tick với `pr_source_read=False` (chưa đọc PR
  comments) phát `unknown_degraded`
  (`pr_comments_not_read_cannot_assert_silence`) cho mỗi event đang
  sống và không chạy thang ping/escalate/takeover — chưa đọc nguồn
  PR thì không khẳng định worker im lặng. `run_tick(...,
  sources_read=[...])` suy ra cờ này từ danh sách nguồn đã đọc.
- State bền gồm `trace_events` (winner/duplicate evidence) và
  `processed_comment_ids`; restart không hồi sinh verdict trùng.
- Fault-injection bắt buộc trong `simulate_production` +
  `TraceIngestDuplicateFenceTest`: `pr_only_claim_pass` (replay QA
  PR #214 CLAIM/PASS chỉ trên PR), `duplicate_verdict_after_winner`
  (replay PR #217/#218), `pr_source_unread_no_false_ping`,
  `out_of_order_pr_before_issue_done`, `wrong_head_verdict`; poll
  lặp/stale STATUS giữ nguyên hợp đồng cũ. Overhead đo bằng
  `benchmark` gồm `comment_ingest_median_ms_per_comment`.
- Giới hạn: hook 60 giây phải thật sự poll cả Issue lẫn PR comments
  và truyền `sources_read` trung thực; chưa QA exact-head + merge +
  sync deployed từng vai + trace thật thì không tuyên bố
  production-closed.

## Takeover/duplicate fence poison + malformed ingest (26/12/2026)

Event `gameplay-fault-injection-takeover-duplicate-20261226-2137`
(ASSIGN Lead `8095523292`, Issue #259) chạy fault-injection trên main
`232f51e` (takeover fence cũ/mới, duplicate CLAIM/DONE/verdict,
stale/missing/future fence) và tìm thấy ba lỗ hổng production trong
`watchdog_takeover.py`, đã sửa cùng PR:

- CLAIM/DONE comment mang fence cũ/tương lai (hoặc sai owner) đến sau
  takeover từng được ghi vào winner slot của duplicate fence *trước*
  khi coordinator kiểm fence, nên CLAIM/DONE hợp lệ của lượt thay thế
  (fence mới) bị classify `duplicate_non_official` và assignment kẹt
  `assigned`/`claimed`. Nay chỉ trace đúng current fence + đúng owner
  mới được giữ winner slot; trace lệch fence/owner bị reject tại
  nguồn (`reject_stale_fence`/`reject_unknown_fence`/
  `reject_owner_mismatch`), không chạm winner/duplicate evidence.
  Event chưa đăng ký cũng không set winner.
- Verdict từng bỏ qua fence hoàn toàn: verdict fence cũ, thiếu fence
  (mặc định legacy 1 khi parse comment) hoặc fence tương lai vẫn
  thành `verdict_official` + `expectation_complete` sau takeover.
  Nay verdict đối chiếu current fence của coordinator khi event đã
  đăng ký; lệch fence bị reject (`verdict_fence_stale`/
  `verdict_fence_missing`/`verdict_fence_future`), không complete
  expectation, không mở đường merge. Verdict đúng fence mới vẫn
  official như cũ.
- Record malformed từng crash ingest (`int(None/list/dict/NaN/Inf)`
  cho fence, id unhashable) hoặc được chấp nhận với `at`
  bool/NaN/Inf. Nay `ingest` validate fail-closed
  `reject_malformed_record` (fence nguyên không âm, assign fence >= 1,
  `at` hữu hạn không bool, id scalar, owner/source/head/work_key/
  result là string) và không đánh dấu processed, nên bản sửa gửi lại
  cùng `trace_id` vẫn land được.

Regression: `TakeoverDuplicateFencePoisonTest` trong
`test_coordinator_takeover.py` (stale DONE/CLAIM, future CLAIM,
wrong-owner CLAIM, verdict stale/missing/future sau takeover,
malformed matrix).

Bổ sung sau QA FAIL PR #268 `8096746406` (event
`gameplay-fix-pr268-at-owner-poison-20261226-2242`): `at` int cực lớn
(`at=+-10**400`) từng crash `OverflowError` ngay trong
`math.isfinite(at)`; nay int so sánh exact
`abs(at) <= sys.float_info.max` không qua float, float mới dùng
`math.isfinite`. CLAIM/DONE/verdict thiếu owner (`None`/rỗng) từng
lọt qua owner-mismatch check, chiếm winner slot và làm CLAIM hợp lệ
bị `suppress_duplicate`; nay fail-closed `reject_malformed_record`
(reason `owner_missing_for_worker_trace`) trước winner/processed.
Regression: malformed matrix thêm `at=+-10**400`, `owner=None`/`""` và
`test_missing_owner_claim_does_not_poison_winner`. Giới hạn còn lại: verdict cho event chưa từng
đăng ký assign với coordinator không có current fence để đối chiếu
(vẫn theo head/work_key winner như cũ); coordinator API trực tiếp
vẫn giả định fence là `int` theo type hint — đường production qua
`watchdog_takeover.ingest` đã validate. Chưa QA PASS + merge + sync
deployed từng vai thì không tuyên bố production-closed.

## Dead CLAIM -> ping -> fence takeover end-to-end (27/12/2026)

Issue #259, event `gameplay-dead-claim-takeover-fi-20261227-0027`
(ASSIGN Lead `8098953070`, main `74f4d2c`). Simulator phía trên chứng
minh không trạng thái nào treo im lặng, nhưng chưa có fence/lease/
validate trace nên chưa chứng minh được chuỗi takeover production.
`DeadClaimTakeover` + `simulate_takeover()` + `verify_takeover_matrix()`
trong `fault_injection.py` đóng khoảng đó ở tầng simulator thuần
(không I/O, đồng hồ ảo, deterministic):

- CLAIM chết (không heartbeat hợp lệ): coordinator ping tối đa 2 lần
  (`MAX_PINGS`, cách nhau `ping_interval_s=180`, quá hạn heartbeat
  `300s`); cạn ping mà lease (`lease_s=900` từ CLAIM) chưa hết thì
  hành động tường minh `wait_lease_expiry` — không im lặng, caller
  dedupe theo fence/ping_count — và takeover đúng tại/sau lease expiry:
  `fence += 1`, assignment reset `assigned`, owner cũ bị fence chặn.
- Worker thay thế CLAIM/PR/DONE dưới fence mới; mọi trace fence cũ
  (DONE/PR/heartbeat muộn của owner đã chết) bị `reject_stale_fence`,
  fence tương lai `reject_unknown_fence`, sai owner
  `reject_owner_mismatch` — không chạm state của lượt thay thế.
- Duplicate terminal/PR/CLAIM/trace_id bị suppress và đếm
  (`suppress_duplicate_terminal`/`_pr`/`_claim`/`_trace_id`): đúng một
  PR và một DONE được tính, không duplicate PR/DONE. Chu kỳ chết thứ
  hai takeover tiếp fence+1 (fence tăng đơn điệu, không tái dùng).
- Heartbeat/checkpoint rỗng (thiếu/trắng `progress`)
  `empty_heartbeat`/`empty_checkpoint` và một dòng (có `progress`,
  thiếu `next_step`) `one_line_heartbeat`/`one_line_checkpoint` bị
  reject fail-closed theo cùng chuẩn: không reset thang ping, không
  gia hạn lease, không đổi `last_trace_at`. Checkpoint không còn là
  đường vòng qua cổng heartbeat.
- Trace tương lai/thời gian lùi: `future_skew_s=120` là dung sai rõ
  ràng. Trace có `at` vượt thời gian coordinator đã quan sát + 120s
  (hoặc, khi chưa có tick, vượt `last_trace_at + lease_s + 120s`) bị
  `reject_future_trace`; `at` lùi hơn `last_trace_at - 120s` bị
  `reject_time_regression`. Cả hai không chạm state/thang ping/
  `last_trace_at` và không đánh dấu processed, nên heartbeat
  `at=10**9` không còn tắt watchdog và bản sửa cùng `trace_id` vẫn
  land được.
- `tick(now)` validate finite-number không bool trước mọi quyết
  định: NaN/Inf/`10**400`/str/None/bool/list bị
  `reject_malformed_tick:not_finite_number`, không ping, không
  takeover, không crash, không chạm thang ping/state; tick lùi quá
  dung sai bị `reject_malformed_tick:time_regression`.
- Trace malformed (không phải dict, kind lạ, fence bool/0/âm/thiếu,
  owner thiếu/rỗng, `at` bool/NaN/Inf/`+-10**400`, `trace_id`
  unhashable, hoặc lone-surrogate/control character trong
  `owner`/`trace_id`/`progress`/`next_step` —
  `unsafe_string:<field>`) bị `reject_malformed_trace:<reason>` trước
  khi chạm state/winner slot và không đánh dấu processed, nên bản
  sửa gửi lại cùng `trace_id` vẫn land được.

Matrix 8 scenario (`dead_claim_takeover_e2e`, `empty_heartbeat`,
`one_line_heartbeat`, `stale_fence_done`, `duplicate_terminal`,
`malformed_trace`, `takeover_after_lease`, `healthy_no_takeover`) +
test chu kỳ chết thứ hai/fence tương lai/sai owner và regression
G1–G4 của QA FAIL `8100656450` (future/regressed trace, malformed
tick, empty checkpoint, unsafe string) trong `DeadClaimTakeoverTest`
(36 test):

```bash
python3 tools/lead_automation/fault_injection.py --takeover-matrix
python3 tools/lead_automation/fault_injection.py --simulate-takeover dead_claim_takeover_e2e
python3 tools/lead_automation/test_fault_injection.py
```

Giới hạn/residual còn lại: đây là bằng chứng simulator/spec cho hợp
đồng takeover, không phải production caller. Đường production vẫn là
`watchdog_takeover.py`/`coordinator_takeover.py` (Dev-Platform wiring,
ngoài `target_files` của slice này — không sửa hai file đó, không sửa
snapshot PR #270). Chưa QA PASS exact-head + Lead merge + sync deployed
+ caller production chạy matrix này trên trace thật thì không tuyên bố
production-closed; `official_percent` vẫn null, PR #200 không merge
trước Hào.

Docs-sync gate: PR sửa `tools/*` phải mang trường máy đọc
`docs_sync:` trong PR body. Slice này khai `docs_sync: not_required`
kèm lý do cụ thể vì tài liệu module này (`FAULT_INJECTION.md`) đã cập
nhật cùng PR, còn các file README nằm ngoài `target_files` Lead giao
cho event này.

## Live-path wiring fault injection (Issue #259, 2026-12-27)

`TestProductionWiringLivePath` in `test_coordinator_takeover.py`
replays the production caller path end to end:

- CLAIM-then-silence through `watchdog.py cmd_check` emits exactly
  one `auto_ping` (ping 1), persists the coordinator dedupe key,
  and a replay from persisted state emits no duplicate ping.
- The same canonical HEARTBEAT comment delivered as both
  `issue_comments` and `pr_comments` in the traces file ingests
  once (comment-id dedupe), renews `last_trace_epoch`, and no
  coordinator ping fires.
- A stale/superseded snapshot (`seq < current_seq`) is rejected
  whole and gates the coordinator
  (`coordinator_skipped_stale_or_malformed`): zero manufactured
  ping/escalate.
- `WatchdogTakeover.run_tick` ingests raw Issue+PR comments
  idempotently (duplicate comment suppressed and counted); with
  only the Issue source read it emits `unknown_degraded` and runs
  no silence ladder.
- The takeover CLI `tick --events` accepts the dict payload
  (`records` / `issue_comments` / `pr_comments` / `sources_read`)
  and persists state/fence; `--sources-read` overrides the payload.
- QA FAIL PR #271 fault injection: a malformed traces file
  (`{not json`, `{"traces": "x"}`, `{"issue_comments": "abc"}`,
  and element-level non-objects `{"traces": [1]}`,
  `{"issue_comments": [1]}`, `{"pr_comments": [1]}`, bare `[1]`,
  mixed valid + non-object elements, non-string comment `body`,
  `null` comments values; replay of the same malformed payload
  still manufactures no ping)
  gates the `cmd_check` coordinator
  (`trace_file_malformed` +
  `coordinator_skipped_stale_or_malformed`, zero
  `coordinator_actions`) while alert evaluation still runs.
  Malformed takeover inputs -- string/int/unknown-token
  `sources_read` (`"xprx"` must not substring-match `"pr"`),
  non-list/non-object `records`/`issue_comments`/`pr_comments`,
  non-object payloads, invalid JSON events -- fail closed as
  `malformed_tick_input_blocked` (CLI exit 2, one JSON object,
  zero writes, state bytes unchanged, no crash); a later valid
  issue-only tick still emits `unknown_degraded` exactly once.

Existing stale-hook gate, duplicate CLAIM/DONE/verdict, stale/
future/missing fence, malformed record, and dead-CLAIM
ping-x2-then-escalate cases remain covered by the suites above.

Continuation note (cron fallback, Issue #259): docs-sync gate requires the exact one-line `docs_sync: updated` field in the PR body; the field was added and this commit retriggers CI on the new head. Residual for QA: `cmd_check` coordinator gate is stale/malformed-state/malformed-traces — when no traces payload is present at all the coordinator still runs from expectation state, so the caller-side fetcher must keep Issue+PR traces fresh or Lead must accept that silence basis.

- QA FAIL PR #271 field-level fault injection (exact-head
  `ac3269f`): trace element `{"event_id": [], ...}` / `{"event_id":
  {}}` crashed `cmd_check` with `TypeError: unhashable type` in
  `ingest_traces` instead of gating. Regression:
  `test_cmd_check_field_malformed_traces_gate_coordinator` covers
  `event_id`/`role`/`kind` list/dict/int/bool/null/empty,
  `id` list/dict/bool/float, `timestamp_epoch` list/dict/bool/
  junk-string, `fence` bool/string/float/list/zero and
  `generation` dict, non-string `body`, non-object `fields`, plus
  comment-element `id`/`created_at` malformed -- each gates
  (`trace_file_malformed` +
  `coordinator_skipped_stale_or_malformed`, zero
  `coordinator_actions`, no crash) and replay manufactures no
  ping; a valid structured heartbeat trace still ingests, renews
  `last_trace_epoch`, and fires no ping.
