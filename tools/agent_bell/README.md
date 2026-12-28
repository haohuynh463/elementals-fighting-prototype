# Agent bell helper — canonical source (Issue #141, HP-1..HP-4, RP-1..RP-6, M1..M3/FI-1..FI-3, persistence v1.3.0, ACK+CLAIM dedupe v1.3.1, structured-marker-only dedupe v1.4.3, tilde-fence v1.4.4, atomic claim-gate v1.5.0, corrupt gate-field fail-closed v1.5.1)

Helper ép buộc CLAIM/DONE/BLOCKED/NEEDS_HELP/PR + chuông event qua một
đường duy nhất cho mọi worker. Version 1.5.1 (QA FAIL PR #326): gate
record JSON hợp lệ nhưng field corrupt (epoch string/NaN/bool/Inf,
status/token/pid/host sai type, role/event lệch) coi là malformed —
fail-closed khi tươi, chỉ reclaim khi stale theo mtime, không crash
không cướp winner. Version 1.5.0 (Issue #315): atomic
local claim-gate theo role+event_id chống hook+cron wake song song tạo
duplicate CLAIM/PR (xem mục Atomic claim-gate). Version 1.4.4: dedupe chỉ khớp marker
có cấu trúc của chính event — dòng trường `event_id: <id>` hoặc
`event_id[: ] <id>` trên chính dòng marker header, đúng vai/đúng loại,
token khớp chính xác; `event_id` chỉ được nhắc trong
`next_step`/văn bản tự do/trích dẫn blockquote/code fence (backtick lẫn tilde `~~~`)/comment của
event khác không còn tạo false DONE/CLAIM-dedupe (incident sync DONE
nhắc event YAVG trong `next_step` chặn claim/heartbeat của event đó).
CLAIM/DONE thật cùng event vẫn chặn fail-closed; body truncated/API
lỗi vẫn fail-closed không nới lỏng; cửa sổ dedupe/pagination/
request-count giữ nguyên. Giới hạn còn lại: trace cũ không có
`event_id` ở vị trí có cấu trúc (chỉ nhắc tự do) không còn được nhận
diện dedupe — bell/state local vẫn là nguồn bền bù, và mọi trace
canonical/ACK+CLAIM ngắn đều mang `event_id` có cấu trúc. Version 1.3.1: dedupe CLAIM nhận diện
mọi trace claim-family cùng `event_id` của đúng vai, kể cả dạng ngắn
`[Dev-Platform] ACK + CLAIM ... event_id ...` (replay comment
`8006792522`), DONE/BLOCKED đã có cũng chặn CLAIM mới; comment Lead
chỉ nhắc CLAIM/`event_id` không tính là trace worker (match neo đầu
dòng + đúng signature vai). Body CLAIM helper đăng luôn có
`wake_source` tường minh, thiếu thì ghi `unknown`. Version 1.3.0: wiring persistence cho
`ping_decision` phía Lead/watchdog (`ExpectationStore` + CLI
`expectation`, xem mục Expectation/ping dedupe). Version 1.2.1: marker canonical của vai content là
`[Character/Content]` (M1, Issue #141; `[Dev-Content]` cũ chỉ còn được
nhận diện khi dedupe comment đã đăng, đăng mới bằng marker cũ bị từ
chối fail-closed) + primitive thuần `ping_decision` chống duplicate
assign/ping/re-arm ACK (FI-1..FI-3). Version 1.2.0 tham số hoá `--role`
(RP, Issue #141) để QA/worker khác dùng đúng vai, chấm dứt bell thủ
công và nguy cơ đăng sai marker/ghi đè chuông vai khác. Đây là
canonical source trong repo; bản local của từng worker đồng bộ từ đây
sau merge + QA verdict (event riêng, không rollout trong PR này).

## Vai (`--role`)

| `--role` | Marker ký tên | Bell branch | State file |
|---|---|---|---|
| `gameplay` | `[Dev-Gameplay]` | `agent-events-gameplay` | `state-gameplay.json` |
| `presentation` | `[Dev-Presentation]` | `agent-events-presentation` | `state-presentation.json` |
| `platform` (mặc định) | `[Dev-Platform]` | `agent-events-platform` | `state.json` (legacy v1.1.0) |
| `qa` | `[QA]` | `agent-events-qa` | `state-qa.json` |
| `content` | `[Character/Content]` | `agent-events-content` | `state-content.json` |
| `flex` | `[Flex]` | `agent-events-flex` | `state-flex.json` |

- Không truyền `--role` = `platform`, tương thích v1.1.0 (marker, bell
  branch và state file legacy giữ nguyên).
- EVENT.txt ghi `role=<role>`, bell message
  `agent-event <role> <claim|done|blocked|needs-help|pr> issue-<N>`.
- Fail-closed, không đăng comment/ghi chuông khi: role lạ; body marker
  không khớp `--role` (kể cả body chứa marker của vai khác); state
  record của vai khác; bell EVENT.txt cùng `event_id` nhưng `role`
  khác. Dedupe chỉ nhận marker của đúng vai (bỏ variant bare `[CLAIM]`
  của v1.1.0 để không nhận nhầm CLAIM vai khác).

## Cách gọi

```bash
# Hook/cron wake: giành claim-gate TRƯỚC mọi CLAIM/làm việc/mở PR.
# Winner (exit 0) giữ claim_gate_token; loser exit 7 duplicate, dừng ngay.
python3 tools/agent_bell/agent_bell.py claim-gate --role qa --event-id <event_id> --state-dir <shared-state-dir>
python3 tools/agent_bell/agent_bell.py claim --role qa --issue <N> --event-id <event_id> --body-file <file> --wake-source <hook-60s|cron|manual> --state-dir <shared-state-dir> --claim-gate-token <token-từ-claim-gate>
python3 tools/agent_bell/agent_bell.py done  --role qa --issue <N> --event-id <event_id> --body-file <file> --wake-source <...>
python3 tools/agent_bell/test_agent_bell.py   # mock, không ghi GitHub
```

Body bắt buộc chứa marker của đúng vai, ví dụ `[QA] CLAIM|DONE|...`
với `--role qa`, và `event_id`.

## Atomic claim-gate (v1.5.0/v1.5.1, Issue #315)

Dedupe đọc comment GitHub không atomic: hook và cron cùng wake một
event đều đọc "chưa có CLAIM" rồi cùng post CLAIM, cùng mở PR
(duplicate PR #321/#322). Claim-gate đóng khe này ở local trước mọi
post/PR:

- Gate là record `<state-dir>/claim-gates/<sha256(role+event_id)>.json`
  tạo bằng atomic `link(2)` (fail nếu đã tồn tại, tương đương `O_EXCL`
  nhưng reader không bao giờ thấy file dở dang). Đúng một wake thắng
  quyền CLAIM/làm việc/mở PR cho role+event_id; lượt thua exit
  duplicate rõ ràng, không post: `claim-gate` exit 7, `claim` trả
  `status: duplicate-claim-gate` (kèm `comment_id` của winner khi đã
  có) và không đọc/ghi GitHub.
- Hook và cron **bắt buộc dùng chung một `--state-dir`** (mặc định là
  thư mục của helper) và giành gate trước CLAIM/PR: chạy `claim-gate`
  ngay khi wake, winner truyền token in ra vào
  `claim --claim-gate-token <token>` để adopt gate của chính mình.
  `claim` không token cũng tự giành gate (tương thích đường cũ).
  Lượt thua chờ tối đa `--claim-gate-wait-seconds` (mặc định 120 khi
  `claim`, 0 khi `claim-gate`) cho winner xong để báo đúng
  `comment_id`; hết chờ vẫn duplicate, không post.
- Gate trạng thái: `acquired`/`in-progress` -> `comment-posted`/
  `bell-pending` (resumable, giữ `comment_id`) -> `complete`;
  `done`/`blocked` cập nhật gate để CLAIM sau đó trả
  `already-done`/`already-blocked`. Winner lỗi trước khi post thì
  gate được release cho lượt retry; lỗi sau khi post giữ resumable.
- Stale reclaim an toàn: chỉ reclaim gate owner pid đã chết trên
  cùng host (hoặc khác host) **và** tuổi vượt
  `--claim-gate-stale-seconds` (mặc định 900), thực hiện dưới flock
  riêng của gate; gate tươi hoặc owner còn sống không bao giờ bị
  cướp. Gate resumable owner đã chết được reclaim ngay (giữ
  `comment_id`, dedupe GitHub vẫn chạy nên không trùng comment).
  Gate hỏng (malformed) fail-closed khi tươi, reclaim khi stale.
  Record JSON parse được nhưng field corrupt cũng là malformed
  (v1.5.1): validate strict role/event_id/token/status (enum)/pid
  (int dương, không bool)/host/created_epoch/updated_epoch (số hữu
  hạn dương, không bool/string/NaN/Inf, updated >= created) và
  comment_id/comment_time/comment_url/resumed_from nếu có; corrupt
  tươi trả duplicate không crash/không winner, stale theo mtime mới
  reclaim như malformed.
- Event khác hoặc role khác không chặn nhau. Dedupe GitHub hiện có
  (marker+event_id, bell, state) giữ nguyên làm lớp hai.
- Giới hạn: gate là local một máy/state-dir; hai máy khác nhau hoặc
  hai state-dir khác nhau không thấy gate của nhau — dedupe GitHub +
  bell vẫn là lưới cuối, và quy trình ép buộc một state-dir dùng
  chung cho hook/cron của cùng worker.

## HP-1: dedupe/verify không quét toàn thread

- Dedupe: 1 request lấy comment count của Issue, rồi chỉ đọc các trang
  cuối phủ cửa sổ `RECENT_WINDOW = 30` comment (`per_page = 5` để tránh
  Composio `data_preview` truncation). Số request dedupe ≤ 7, hằng số
  theo độ dài thread. Cửa sổ hiệu dụng real backend 26–30 comment
  (Lead chấp nhận ở v1.1.0); duplicate ngoài cửa sổ vẫn fail-closed
  nhờ bell/state.
- Verify: 1 request lấy đúng comment theo id
  (`GITHUB_GET_AN_ISSUE_COMMENT`), không quét thread.
- Kết quả/log ghi `phases`: `dedupe`, `bell_precheck`, `post`, `bell`,
  `verify_comment`, `verify_bell` — mỗi pha `ms` + `requests` đo thật.

Giới hạn dedupe đã biết (incident 23/12/2026): khi cửa sổ đuôi chứa comment dài, Composio có thể trả `data_preview` truncated ngay cả với `per_page` nhỏ; helper fail-closed, không post CLAIM/DONE. Worker đăng một `BLOCKED_SYSTEM` kèm bằng chứng truncation trên Issue việc và chờ Lead cấp ngoại lệ thủ công cho đúng event đó (CLAIM/DONE qua Composio + bell, dedupe thủ công trang cuối) hoặc PR vá helper; không tự vòng qua, không hứa dedupe luôn chạy. Ngoại lệ thủ công chỉ áp dụng cho event Lead chỉ định, không thành đường thường trực.

## HP-2: chống trùng ngoài cửa sổ + fail-closed

- Duplicate trong cửa sổ: dedupe theo marker đúng vai/đúng loại +
  `event_id` có cấu trúc của chính comment (v1.4.3, xem trên),
  smaller-id-wins, CLAIM đầu tiên thắng.
- Duplicate cũ ngoài cửa sổ: bắt bằng (a) `comment_id` trong state
  local của vai, (b) bell `EVENT.txt` của vai: claim sau khi bell đã
  `done` cùng `event_id` bị chặn (`already-done`); bell đã ở đúng
  milestone mà comment ngoài cửa sổ và state local không biết →
  fail-closed exit 5 `blocked-outside-window`, không post trùng.
- Giới hạn còn lại: duplicate cũ ngoài cửa sổ, bell đã chuyển sang
  milestone/event khác và state local mất — helper không thấy comment
  cũ. Biện pháp bù: state local + bell là hai nguồn bền; mất cả hai
  phải đối chiếu thủ công trên Issue trước khi chạy lại.
- Truncation (`data_preview`) hoặc API lỗi: raise trước khi post.

## Test (mock, RP-5)

`test_agent_bell.py` 144 ca: hồi quy toàn bộ v1.1.0 (18 ca: dedupe,
race, bell failure/recovery, marker variant, claim-after-done, thread
600 comment bounded, ca âm ngoài cửa sổ) + v1.2.0 (cả 5 vai
claim+done đúng marker/bell/state, bell các vai cô lập, ca âm role lạ,
mismatch marker/state/bell đều fail-closed không post) + v1.2.1
(marker canonical `[Character/Content]`, body `[Dev-Content]` bị từ
chối, comment legacy dedupe không đăng trùng, 7 ca fault-injection
`ping_decision`: duplicate assign cùng `work_key`, ping trùng
event/kind/deadline, ping đầu tiên được gửi, ping sau CLAIM và
amendment sau DONE không re-arm ACK, stale STATUS không xóa/tạo
expectation) + v1.3.0 (16 ca persistence: assign đầu send, duplicate
assign một hiệu lực, 8 lượt Lead song song đúng một send nhờ flock,
stale STATUS không tạo/không xóa expectation, restart/replay
idempotent, amendment sau CLAIM/DONE không re-arm, state/source/
field thiếu, state lưu hỏng, cặp event_id/work_key lệch một khóa
và transition trái guard (`done` terminal) đều fail-closed không
ghi đè) + v1.3.1 (8 ca ACK+CLAIM dedupe: replay ACK+CLAIM ngắn
`8006792522`, CLAIM canonical, DONE/BLOCKED chặn CLAIM, event khác
không chặn, comment Lead nhắc CLAIM không tính trace worker,
`wake_source` tường minh/mặc định `unknown`) + v1.4.3/v1.4.4 (10 ca
false-done-dedupe: DONE event khác nhắc `event_id` trong `next_step`/
blockquote/code fence backtick/tilde-fence/văn bản tự do, token prefix/suffix gần giống,
DONE sai vai, DONE trích trong HEARTBEAT đều không chặn CLAIM; DONE/
CLAIM thật với dòng trường `event_id:` vẫn chặn/dedupe fail-closed)
+ v1.5.0 (11 ca claim-gate fault-injection: 8 process claim song song
cùng event đúng 1 winner/1 comment/1 bell/7 duplicate cùng
comment_id; 8 lượt claim-gate song song đúng 1 winner exit 0 kèm
token, 7 duplicate exit 7 không lộ token; gate đang giữ chặn CLAIM
không post, token adoption CLAIM được, rerun sau complete duplicate;
event/role khác không chặn; stale dead-owner reclaim, gate tươi
không bị cướp; malformed tươi fail-closed, stale reclaim) + v1.5.1
(15 ca corrupt gate-field regression QA FAIL PR #326: epoch
string/NaN/bool/Inf, status list/unknown, token/pid/host sai type,
role/event mismatch, comment_id corrupt đều fresh duplicate
fail-closed không crash/không steal; corrupt stale theo mtime
reclaim).

## Expectation/ping dedupe (FI-1..FI-3)

`ping_decision(expectation, ping)` là hàm thuần (không I/O) canonical
cho Lead/watchdog: chỉ quyết định `send` mới được ping/re-arm ACK;
duplicate assign cùng `work_key`, ping trùng event/kind/deadline,
ping/amendment sau CLAIM/DONE và stale STATUS đều không re-arm, stale
STATUS không xóa expectation đang có và không tạo expectation mới.
Persistence (v1.3.0, Lead ASSIGN 7977890698): `ExpectationStore`
lưu expectation record bền trong `expectations.json` ở state dir của
Lead/watchdog, key theo `work_key`, mỗi ping lưu
`kind`+`deadline`+`source`+`recorded_at` (khóa dedupe
work_key+event_id+kind+deadline). Mọi thao tác đọc lại file dưới
`flock` độc quyền và ghi atomic tmp+replace: hai lượt Lead song song
chỉ một assign/ping hiệu lực (`send`), lượt còn lại `duplicate`;
restart/replay cùng signal idempotent; stale STATUS không tạo,
không xóa, không re-arm expectation; amendment/ping sau
`claimed`/`done` trả `already-acked`/`already-done`, không re-arm
ACK. State enum `assigned|claimed|done|blocked` và source enum
`assign|ping|amendment|stale-status` validate fail-closed: giá trị
lạ, thiếu field, hoặc file lưu hỏng đều raise trước khi ghi, file
giữ nguyên. Chỉ decision `send` mới được ping/re-arm và mới ghi
state; các decision còn lại không đổi file. Cặp `event_id`/`work_key`
lệch một trong hai khóa so với expectation đã lưu (QA FAIL PR #168)
raise fail-closed, không ghi file, không append ping vào expectation
cũ và không tạo expectation cho `work_key` mới; ngoại lệ duy nhất:
cùng `work_key`, `event_id` mới sau `done` giữ `already-done`
(không ghi, không re-arm; expiry/delete expectation hoãn sau pilot).
`record_state` có transition guard: `done` là terminal (không
`done -> assigned/claimed/blocked`), không transition nào quay về
`assigned`; replay cùng state idempotent; transition trái guard
raise fail-closed, file giữ nguyên.

```bash
# Lead/watchdog ghi signal; chỉ ping khi may_ping=true
python3 tools/agent_bell/agent_bell.py expectation --state-dir <lead-state-dir> \
  --ping-json '{"event_id":"...","work_key":"...","kind":"assign","deadline":"...","source":"assign"}'
# Worker đổi trạng thái (CLAIM/DONE/BLOCKED) -> không re-arm ACK
python3 tools/agent_bell/agent_bell.py expectation --state-dir <lead-state-dir> \
  --work-key <work_key> --expectation-state claimed
```

Giới hạn còn lại: persistence là file local của máy Lead/watchdog
(không phải coordinator phân tán); mất file thì expectation mất —
khi đó đối chiếu STATUS/Issue trước khi arm lại. Rollout bản local
cho từng vai sau merge + QA verdict là event riêng.

## Quy trình ép buộc

1. `flock` theo vai suốt thao tác; lượt trùng thấy comment/state của
   lượt thắng cùng vai.
2. Dedupe cửa sổ đuôi + bell precheck đúng vai như trên.
3. Post comment qua Composio MCP (không nhúng secret), ghi state từng
   phần kèm `role`.
4. Chuông `EVENT.txt` trên `agent-events-<role>`.
5. Verify comment id + bell head/message/role rồi mới `complete`.
6. `done` chặn (exit 3) nếu thiếu claim hoàn chỉnh + bell_claim cùng
   vai/event.
7. Chuông lỗi sau post: exit 4 `bell-pending`, chạy lại bổ sung chuông.

FI-4 (bell lỗi sau comment) giữ nguyên cơ chế `bell-pending` ở mục
Quy trình ép buộc bước 7: chạy lại cùng lệnh chỉ bổ sung chuông,
không đăng comment trùng.

## Heartbeat schema + continuation gate (v1.4.2, CG-1/CG-2, Issue #141)

CLAIM/HEARTBEAT/DONE phải đi qua trường có cấu trúc
(`--fields-json`/`--fields-file`) hoặc body đủ dòng `field: value`;
thiếu trường bắt buộc thì helper từ chối trước khi post/ring
(exit 2, `schema rejected`), không còn CLAIM/HEARTBEAT một dòng.

- CLAIM: `target_files`, `ttl_deadline`, `current_step`,
  `next_checkpoint_at`; `pickup_seconds > 60` bắt buộc
  `late_pickup_report` đủ `pickup_seconds`, `wake_source`,
  `evidence`, `impact`, `tried`, `proposed_solution`,
  `decision_needed_from_Lead`.
- HEARTBEAT: `progress`, `target_files`, `current_step`,
  `evidence`, `next_step`, `next_checkpoint_at`, `blocker`
  (`none` nếu không kẹt). Heartbeat chỉ post comment, không ring
  chuông đè mốc claim; progress fingerprint không đổi bị từ chối
  (không gia hạn lease); heartbeat trước CLAIM hoặc sau DONE bị
  từ chối. Watchdog (`tools/lead_automation/watchdog.py`) kiểm tra
  cùng schema ở phía Lead: heartbeat thiếu trường/progress không
  đổi không gia hạn, ghi incident + `ping_required`.
- DONE: `duplicate_attempts`, `duplicate_sources`,
  `card_count_routine`, `acceptance_map`, `overhead`
  (`latency_ms`/`requests`/`token_proxy` đã đo), `next_step`.
- Whitespace-only là missing ở mọi trường bắt buộc (structured và
  body-lines, gồm BLOCKED/NEEDS_HELP `blocker`/`next_step`, CLAIM
  `current_step`); `ttl_deadline`/`next_checkpoint_at` phải parse
  được như watchdog (`not-a-time`/`garbage` bị từ chối); DONE
  `overhead` phải có số đo thật (dict numeric, JSON string hoặc
  `key: <số>`; chuỗi chỉ chứa tên key bị từ chối) và
  `acceptance_map` phải là mapping không rỗng với giá trị thật
  (chuỗi `x` bị từ chối). Sửa QA FAIL PR #185 exact-head `71188e0`.
- `continuation-check --event-id <id>`: cổng cuối lượt (CG-2).
  Chỉ sạch khi đã có PR/DONE/BLOCKED/NEEDS_HELP hoàn chỉnh hoặc
  heartbeat tiến độ thật sau CLAIM; chỉ ACK/CLAIM thì exit 6
  `continuation-incident`, không được kết thúc lượt im lặng.

```bash
python3 tools/agent_bell/agent_bell.py heartbeat --issue 141 \
  --event-id <event_id> --role platform \
  --fields-json '{"progress":"...","target_files":["..."],\
"current_step":"...","evidence":"...","next_step":"...",\
"next_checkpoint_at":"2026-12-24T13:00:00+07:00","blocker":"none"}'
python3 tools/agent_bell/agent_bell.py continuation-check \
  --event-id <event_id> --role platform
```

Rollout/sync bản local cho từng vai sau merge + QA verdict là event
riêng; merge PR này không tự tuyên bố process/pilot đạt.

v1.4.2 (heartbeat-bypass enforcement, Issue #141): `ttl_deadline` /
`next_checkpoint_at` in the past are refused before posting
(`stale_field:<name>`), as is a checkpoint after the TTL
(`malformed_field:next_checkpoint_at_after_ttl_deadline`). Manual
comment-API heartbeats bypass the helper by construction; the
watchdog rejects those without extending the lease and records a
120-second supplementary-ping deadline.

Bootstrap tự sync/verify (Issue #141, sync-remaining): mỗi vai
(gameplay/presentation/platform/qa/content) và Lead chạy đầu lượt,
không dựa AI tự nhớ:

```bash
python3 tools/agent_bell/bootstrap_sync.py --role platform \
  --local-dir ~/workspace/agent-bell-helper
# Lead thêm watchdog (mặc định khi --role lead):
python3 tools/agent_bell/bootstrap_sync.py --role lead \
  --local-dir <thư-mục-helper-của-lead>
```

`bootstrap_sync.py` đối chiếu bản deployed với
`tools/agent_bell/CANONICAL_MANIFEST.json` trên `main` (version +
sha256 từng file): khớp thì `verified` exit 0; lệch/thiếu thì tải
canonical bytes từ `main`, verify sha256, backup `.bak-<timestamp>`
rồi thay atomic; fetch/hash lỗi hoặc `--check-only` mà lệch thì
exit 2 BLOCKED và không ghi gì (tải+verify toàn bộ trước khi ghi,
không half-sync). Một vai chỉ được coi là đã sync khi chính vai đó
báo report `verified`/`synced` kèm sha256; không ai tuyên bố hộ vai
khác. Comment tay một dòng bypass helper vẫn bị watchdog từ chối
không gia hạn lease và ghi deadline ping bổ sung 120 giây.

## Deployed-sync manifest + dry-run (Issue #141, 26/12/2026)

`bootstrap_sync.py --dry-run --manifest-file
docs/agents/deployed-sync-manifest.json --canonical-root <checkout>
--deployed-dir <role>=<path>` đối chiếu exact-bytes/checksum SHA-256
watchdog/helper/coordinator/lead_automation canonical với bản
deployed từng vai mà không fetch/ghi/sinh thẻ; manifest cũ lệch
canonical bị từ chối fail-closed. Manifest canonical của thư mục này
đã refresh version 1.4.5 (sha256 `bootstrap_sync.py`/
`test_bootstrap_sync.py` sau PR #234 + dry-run). Chi tiết, bảng
checksum và checklist sync một đợt: `docs/agents/deployed-sync-checksum.md`.

## Lightweight ACK/CLAIM, Flex, anti-card (Issue #259)

- Flex role: `--role flex`, signature `[Flex]`, bell `agent-events-flex`,
  agent-status token `f`, hook `elementals-flex-signal`, prompt role_id
  `flex_worker` (exact bytes pinned from main `696f245`, PR #294 merged;
  `pin_status=pinned_exact_bytes_pending_rollout_metadata`, start
  fail-closed until rollout/metadata chốt — not ready/canary).
  Content1 token `c` unchanged; one active assignment, no self-selected
  or parallel ownership, no self QA-verdict/merge.
- `lightweight_ack_claim(event_id, role, fence, lease_ttl, assign/status/pr_files)`:
  ACK/CLAIM before deep read; target_files derived deterministically
  ASSIGN > STATUS > PR files; empty yields a read-only audit marker
  (never reject the ACK); wrong role/event/fence/type or duplicate
  fails closed zero-write. Segment timestamps
  assign/signal/sentinel_seen/sentinel_exit/wake_received/turn_started/
  ack/claim/first_progress + wake_source/clock_source; missing = unknown.
- Anti-card route allowlist (`route_decision`, `ROUTE_POLICY`): routine
  GitHub/agent-status only via Composio helper `connect.composio.dev` or
  exact Sentinel Atom URLs. Browser/web github.com, native connector,
  curl/wget/gh/API/raw, subdomain/userinfo/query/redirect mutations deny
  zero-network/zero-write with route_decision evidence. A confirmation
  card (`userConfirmationRequired`) stops the run with a dedupeable
  `card_incident_trace` (report_to_hao=true), no retry on another route;
  an approved card never makes a denied route canonical. Advisory until
  QA PASS + merge + sync/canary all roles incl. Flex, routine card_count=0.
