# Sentinel reboot / dead-man policy (Issue #259)

Bối cảnh: incident 2026-12-27 21:01–22:06+07 — Sentinel/hook dừng, cron
fallback đã tắt, VM boot lại ~22:01+07, CLAIM trễ 2.838 giây. Slice này
(ASSIGN 8123904829, event `platform-sentinel-reboot-deadman-20261227-2233`)
đặt gate máy đọc được để không vai nào lặp lại việc tắt cron fallback khi
chưa có bằng chứng reboot canary thật. Validator:
`tools/agents/sentinel_recovery/recovery.py`; hướng dẫn chạy và schema
evidence: `tools/agents/sentinel_recovery/README.md`.

## A1. Canonical policy + machine gate

- **Cấm tắt cron fallback của bất kỳ vai nào** (Dev-Gameplay,
  Dev-Presentation, Dev-Platform, QA, Character/Content) cho tới khi vai
  đó có bằng chứng canary reboot thật đạt, kiểm chứng bằng
  `recovery.py validate --request disable-cron-fallback` exit 0 trên
  evidence máy đọc được của đúng vai/fence đó. Không dựa trí nhớ, prompt
  hay lời khẳng định trong chat.
- Canary reboot thật đạt khi đồng thời:
  1. Sentinel tự khởi động sau boot: `autostart_after_boot=true` và
     `started_at >= reboot_at` (và `>= boot_at` nếu có); mọi mốc
     `reboot_at`/`boot_at`/`started_at`/chain không ở tương lai so
     `evaluated_at` (mốc tương lai là `fail`).
  2. Chuỗi heartbeat/ledger gắn đúng reboot đó: `start -> ... -> exit`
     tại/trước `reboot_at`, rồi `next start` tại/sau `reboot_at` và
     khớp đúng `sentinel.started_at`, liên tục, không gap bất thường
     (gap tối đa 300 giây giữa hai mốc kề). Chain cổ của một reboot
     khác (vd năm 2020 cho canary 2026) là `fail`, không tính.
  3. Pickup một event thật `<= 60` giây (`canary.event_id` +
     `pickup_seconds`).
  4. `duplicate_attempts = 0`, `missed_events = 0`,
     `card_count_routine = 0`.
- Thiếu bằng chứng là `unknown`, **không bao giờ là PASS**; gate
  fail-closed: `allow_disable_cron_fallback` chỉ `true` khi canary đạt
  và mọi check còn lại (role/fence khớp, hook còn poll trong 180 giây,
  heartbeat Sentinel tươi trong 300 giây) đều `pass` tại thời điểm
  `evaluated_at`. Request `disable-cron-fallback` qua CLI bắt buộc
  `--expected-role` + `--expected-fence` khớp evidence và
  `deadman.owner` non-null (quyết định fail-closed của Lead sau QA
  FAIL PR #303, ASSIGN 8124890430); thiếu bất kỳ mục nào thì check
  tương ứng `unknown` và không allow, kể cả khi các check khác pass.
  Cron đã tắt mà canary chưa đạt là `fail`
  (`cron_disabled_without_canary`) — phải bật lại cron ngay.
- Mitigation hiện tại giữ nguyên: từng vai tự bật lại cron fallback trong
  tài khoản của mình theo giao việc của Lead; Dev-Platform không tự đổi
  cron/autostart trong tài khoản vai khác. Gate/runbook/evidence format
  này để từng vai thực thi và canary sau QA PASS/merge/sync.

## A2. Recovery validator

`recovery.py` kiểm tra trạng thái cron fallback + hook + Sentinel
autostart evidence theo vai từ một file JSON evidence (schema chặt, đúng
key, `schema_version` phải là int thật bằng 1 — float/string/list/dict/
bool đều malformed, bool không tính là int ở mọi trường số, timestamp
phải có timezone, reject NaN/Infinity/duplicate key/symlink input).
Phân biệt rõ ba trạng thái mỗi check: `pass` / `fail` / `unknown`
(thiếu bằng chứng). Validate là zero-write, không đọc/ghi secret/token.
Evidence malformed: exit 2, một dòng JSON
`{"status":"malformed","error":"<code>",...}` — input UTF-8 hỏng cũng
vậy (`error=invalid_utf8`), không traceback/exit 1. Gate fail/unknown:
exit 1. Chỉ exit 0 khi `status=pass` (và với
`--request disable-cron-fallback`, khi được phép tắt cron).

## A3. Dead-man ngoài VM + escalate ACK quá hạn

Thiết kế điểm ép (validator tính quyết định, không tự gửi):

- **Owner**: `deadman.owner` trong evidence (vai chịu trách nhiệm
  dead-man; mặc định Dev-Platform cho hạ tầng, Lead là người nhận
  escalate). GitHub (STATUS #15 + Issue work order) vẫn là nguồn sự thật;
  Muse Connection chỉ là kênh escalate, không thay CLAIM/DONE trên
  GitHub.
- **Ngưỡng/state machine** theo `event_id`: đã có ACK -> `none`; tuổi ACK
  `<= ack_threshold_seconds` (60 giây) -> `none`; quá ngưỡng -> `ping`
  tối đa `max_pings` lần, mỗi lần cách `ping_interval_seconds`; hết ping
  mà vẫn không ACK -> `escalate` qua Muse Connection tối đa
  `max_escalations` lần.
- **Dedupe**: replay cho `event_id` đã escalate
  (`last_escalated_event_id` khớp hoặc `escalation_count` đạt trần) ->
  `suppressed_duplicate`, không ping/escalate trùng. Trạng thái ACK
  không rõ (`ack=null`/thiếu field, kể cả `ping_count` hoặc
  `escalation_count` bằng `null` khi ACK đã quá hạn) -> `unknown`,
  không suy count `null` thành `0` để ping/escalate mù — kiểm chứng
  GitHub trước. `deadman.owner` phải non-null mới được allow tắt cron
  fallback (A1); `owner=null` là `unknown`.
- **Residual (chưa wiring, không tuyên bố đã sửa)**: dead-man chạy ngoài
  VM (host độc lập đọc GitHub/ledger và gửi escalate khi VM chết) chưa
  được nối trong slice này; `deadman.external_wired=false` là trạng thái
  thật hiện tại. `blocked_by`: chọn host ngoài VM + wiring escalate qua
  Muse Connection cần quyết định của Lead/Hào (tài khoản/chi phí/secret
  handling), sau đó canary reboot thật từng vai. `owner`: Dev-Platform
  chuẩn bị gate/runbook, Lead quyết định wiring. `deadline` đề xuất:
  2026-12-31T23:59:00+07:00, Lead xác nhận hoặc đặt lại khi giao event
  wiring riêng. Cho tới khi wiring + canary đạt, cron fallback giữ bật
  theo A1.

## A4. Fault-injection

`tools/agents/sentinel_recovery/test_recovery.py` bao phủ: VM reboot
không autostart; Sentinel start trước reboot; cron tắt khi chưa canary;
thiếu canary/field null là `unknown`; Sentinel PID chết/heartbeat stale;
chain thiếu restart hoặc gap bất thường; chain cổ không gắn reboot,
`next start` không khớp `started_at`, mốc reboot/boot/started/chain ở
tương lai; hook im/disabled/unknown; pickup >60 giây,
duplicate/missed/card >0; sai vai/sai fence; `disable-cron-fallback`
thiếu `--expected-role`/`--expected-fence`/`deadman.owner` không allow;
evidence malformed (extra/missing key, bool-as-int, `schema_version`
float/string/list/dict, role/timestamp sai, chain không monotonic, số
âm, NaN, duplicate key, symlink, UTF-8 hỏng); ACK quá hạn ping ->
escalate; `ping_count`/`escalation_count` null là `unknown`; escalate
trùng/replay bị suppress; ACK unknown không escalate mù; CLI một dòng
JSON, exit code 0/1/2, zero-write. Canary PASS thật mới mở quyền tắt
cron.
