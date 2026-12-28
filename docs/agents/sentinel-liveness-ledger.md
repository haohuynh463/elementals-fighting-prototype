# Sentinel liveness ledger — spec canonical v1 (Issue #259)

Event: `gameplay-sentinel-liveness-ledger-pilot-20261227-1652`
(Dev-Gameplay, ASSIGN 8117330249, base main
`696f245c64f7748f81273726a174c167959802b7`). Pilot spec + implementation
chỉ trong 4 target_files; **chưa wiring production**: không sửa
`emergency_sentinel`, shared README, manifest, hook/cron của vai nào,
không cài cho Flex/vai khác, không tuyên bố rollout/production-closed
trước QA PASS exact-head + merge main SHA + sync/canary từng vai.

Code: `tools/agents/sentinel_liveness/ledger.py` +
`test_ledger.py` (33 test). Cách chạy ở
`tools/agents/sentinel_liveness/README.md`. Spec này là nguồn sự thật;
code lệch spec là bug của code.

## Vì sao

Restore evidence 8117290846 chỉ chứng minh process sống tại thời điểm
kiểm, không chứng minh wake bền. Ledger này là bằng chứng máy đọc,
append-only, để hook 60 giây (khi Lead giao wiring) phân biệt được
"Sentinel đang sống thật" với "hook/cron vừa đánh thức một lượt" —
hook/cron wake **không tự chứng minh** Sentinel live.

## Định dạng

- Một file JSONL cho mỗi vai (vd `gameplay.jsonl`), một record nguyên
  vẹn mỗi dòng, canonical JSON (key sort, separator gọn, ASCII), dòng
  tối đa 8192 byte, kết thúc bằng `\n`.
- `schema_version: 1` (int đúng giá trị; version khác fail-closed).
- Timestamp ISO 8601 nguyên giây, bắt buộc timezone
  (`2026-12-27T16:00:00+07:00` hoặc `...Z`); naive, fractional,
  epoch-int, năm ngoài 2020–2100 đều invalid.
- Không ghi secret/token/credential vào bất kỳ field nào; field lạ
  (kể cả field tên secret/token) bị reject vì exact field set, giá trị
  chứa marker secret (`ghp_`, `password`, `api_key`, ...) bị reject.
- Role enum: `gameplay|presentation|platform|qa|content|lead|flex`, cố định
  trong toàn bộ chain của một ledger (`flex` thêm 2026-12-28 sau khi
  Flex Sentinel heartbeat tươi nhưng ledger enforce BLOCKED_SYSTEM
  `invalid_record` vì enum thiếu `flex`; role lạ vẫn fail-closed).

## Event model

Exact required-field set theo từng `event_type`; missing/extra đều
fail-closed.

| event_type | Field (ngoài `schema_version`, `event_type`, `role`) |
|---|---|
| `started` | `supervisor_pid`, `supervisor_identity`, `child_pid`, `child_identity`, `started_at`, `baseline_token`, `baseline_seq`, `poll_seconds`, `max_runtime_seconds` |
| `heartbeat` | `supervisor_pid`, `supervisor_identity`, `child_pid`, `child_identity`, `heartbeat_at`, `seq` |
| `exited` | `supervisor_pid`, `supervisor_identity`, `child_pid`, `child_identity`, `started_at`, `exit_at`, `exit_code`, `exit_reason`, `event_key`, `event_seq` |
| `acked` | `supervisor_pid`, `supervisor_identity`, `event_key`, `event_seq`, `acked_at` |
| `restarted` | `previous_supervisor_pid`, `previous_supervisor_identity`, `previous_child_pid`, `previous_child_identity`, `previous_exit_at`, `supervisor_pid`, `supervisor_identity`, `child_pid`, `child_identity`, `restarted_at`, `gap_seconds`, `restart_count`, `backoff_seconds`, `baseline_token`, `baseline_seq`, `poll_seconds`, `max_runtime_seconds` |

- **Process identity chống PID reuse**: chuỗi
  `<boot_id>:<start_ticks>` (Linux: `/proc/sys/kernel/random/boot_id`
  rút gọn + field 22 của `/proc/<pid>/stat`). PID tái sử dụng có
  `start_ticks` khác nên identity mismatch chứng minh reuse. Restart
  với cùng pid **và** cùng identity là duplicate supervisor, reject;
  cùng pid khác identity là reuse hợp lệ.
- `exit_reason` enum: `event|timeout|error|stopped|max_cycles|killed`.
  `event_key`/`event_seq` bắt buộc non-null khi `exit_reason=event`,
  bắt buộc null với mọi reason khác. `acked` xác nhận event đã được
  xử lý (ack sau restart vẫn hợp lệ, miễn đúng key/identity và
  `acked_at >= exit_at`, ack đúng một lần).
- `gap_seconds` phải bằng đúng `restarted_at - previous_exit_at`.
- Backoff xác định: exit sạch (`event|stopped|max_cycles|timeout`)
  restart ngay (`backoff_seconds` được phép 0); exit `error|killed`
  backoff `5,10,20,40,60` cap cứng 60 giây theo chuỗi failure liên tiếp
  (cùng ladder/cap với watchdog killed-child restart, Issue #315
  cycle 4; cap 300 giây cũ đã bỏ),
  và `gap_seconds >= backoff_seconds`. Hai reset (event
  `gameplay-sentinel-autostart-20261228-0952`, chain tự suy từ
  identity/timestamp, writer không tự khai): boot-identity đổi so run
  trước (VM reboot) thì backoff 0 — downtime đã là backoff, không
  cộng thêm backoff sau VM down; run trước khỏe >=300 giây thì reset
  về bước đầu 5 giây thay vì `restart_count` cộng dồn trọn đời.
  Crash loop cùng boot/run ngắn giữ nguyên exponential cap.

## Strict validation (trước ghi và khi đọc)

Không coercion ở bất kỳ seam nào:

- int phải là int thật: bool-as-int, float (kể cả `1.0`), NaN,
  Infinity, numeric string, huge int ngoài miền đều reject. Miền:
  pid 1..4194304, seq 0..2^53-1, `poll_seconds` 1..3600,
  `max_runtime_seconds` 1..86400, `exit_code` -128..255,
  `gap_seconds` 0..2592000, `backoff_seconds` 0..3600.
- JSON line: duplicate key, hằng `NaN`/`Infinity`, dòng trống, không
  phải UTF-8, dòng quá dài đều corrupt/invalid.
- Mọi field phải đúng type trước mọi lookup: giá trị list/dict
  (unhashable, vd `event_type: ["started"]` hoặc `{"x": 1}`) ở bất kỳ
  field nào — kể cả `event_type`/`role`/`exit_reason` — đều
  `invalid_record`/`ledger_corrupt` fail-closed, không bao giờ raw
  `TypeError`/traceback; `assess_liveness` trả decision not-live
  `ledger_corrupt`, CLI in đúng một dòng strict JSON exit 2, append
  vào ledger corrupt hoặc record sai type đều zero-write. CLI
  `validate` trên ledger thiếu/rỗng cũng fail-closed
  (`ok=false, error=no_ledger`, exit 2), không đọc thành bằng chứng
  liveness.
- Thứ tự thời gian: primary timestamp không giảm dọc chain;
  `exit_at >= started_at`; timeout exit không trước
  `max_runtime_seconds - poll_seconds`; heartbeat `seq` không giảm.
- Chain là state machine: `idle -started-> active -heartbeat-> active
  -exited-> exited -restarted-> active`; `started` khi đang active là
  duplicate supervisor; `restarted` phải khớp đúng identity/exit của
  run trước; heartbeat/exit phải khớp identity của run đang active;
  ack không có event chưa ack, hoặc ack trùng, đều corrupt.
- Mọi vi phạm khi append: **zero-write** (file không đổi một byte).
  Khi đọc: `ledger_corrupt` kèm `valid_prefix_records` — record hợp
  lệ trước điểm corrupt vẫn đếm được, nhưng không bao giờ đọc thành
  live.

## Append bền + đồng thời + rotation

- Khóa liên tiến trình bằng `flock` trên `<path>.lock` (POSIX; nền
  tảng không có `flock` fail-closed `unsupported_platform`). Toàn bộ
  đọc-validate-ghi nằm trong khóa: hai supervisor đua `started` thì
  đúng một thắng, append đồng thời không rách dòng.
- Append một `write` duy nhất trên fd `O_APPEND`, `flush`+`fsync`
  file trước khi nhả khóa; tạo file/rotation xong `fsync` thư mục
  (best-effort nơi filesystem không hỗ trợ — giới hạn ghi rõ: trên
  filesystem không tôn trọng `fsync`/thư mục, độ bền sau mất điện
  không được bảo đảm, nhưng corrupt tail vẫn bị phát hiện khi đọc).
- Crash giữa append để lại tail không có `\n` cuối hoặc JSON dở:
  đọc ra `ledger_corrupt` (truncated tail), append tiếp bị từ chối
  zero-write; record hợp lệ trước đó không mất/không đọc sai.
- Size cap mặc định 4194304 byte / 4MiB (tối thiểu 1024; nâng từ
  262144 sau sự cố Flex Issue #315 2026-12-28: ledger 262046B/931
  records, headroom 98B, append biên bị `rotation_blocked_active`
  zero-write và heartbeat đứng yên), retention mặc định
  4 archive `<path>.1` (mới nhất) .. `<path>.N` (cũ nhất); đọc nối
  cũ→mới thành một chain. Rotation **chỉ tại biên run**: segment bị
  niêm phong phải kết thúc ở trạng thái exited/acked và segment mới
  mở bằng `started`/`restarted`. Cap chạm giữa run **không bao giờ
  BLOCKED run** (heartbeat 20s làm segment đầy sau ~5 giờ, ngắn hơn
  max-runtime 6 giờ; từ chối heartbeat từng làm watchdog kill child
  rồi reconcile `exited` cũng bị cap chặn thành deadlock restart):
  - `heartbeat` chạm cap **coalesce tại chỗ** vào dòng heartbeat
    cuối của segment (ghi đè đúng độ dài dòng cũ, đệm space, fsync,
    trong cùng khóa; chỉ heartbeat mới nhất — thứ liveness đọc —
    còn lại, record count không đổi, segment không phình). Nếu chưa
    có dòng heartbeat để coalesce hoặc dòng mới dài hơn (seq thêm
    chữ số), append một heartbeat vượt cap rồi các heartbeat sau
    coalesce vào dòng đó: segment vượt cap tối đa một dòng
    heartbeat. Crash giữa ghi đè chỉ rách đúng dòng heartbeat đó và
    bị đọc thành `ledger_corrupt` fail-closed.
  - `exited`/`acked` luôn append, vượt cap nếu cần (bị chặn trên:
    một exit mỗi run, một ack mỗi event), nên reconcile run chết
    giữa segment đầy và ack bằng chứng không bao giờ bị cap từ chối;
    `started`/`restarted` kế tiếp sẽ rotate tại biên.
  Cảnh báo sớm cap: `cap_status(path, max_bytes=4194304)` trả
  `size_bytes`/`headroom_bytes`/`utilization`/`warning`, với
  `warning=True` từ 80% cap (`CAP_WARNING_RATIO=0.8`); mọi decision
  của `assess_liveness` (kể cả corrupt/no-ledger) kèm `cap` +
  `cap_warning` để segment sắp đầy được surface trước khi chạm cap
  giữa run. `cap_warning` một mình không đổi live/escalate — là tín
  hiệu bảo trì. Ledger hiện hữu dưới cap mới không cần xóa/rotate
  tay: append `exited` reconcile/`restarted`/heartbeat đi tiếp.
  Sau merge, Flex owner: sync bản mới, một controlled restart duy
  nhất, verify append `restarted` + heartbeat tiến + ack backlog,
  quyết autostart; không xóa/rotate ledger Flex bằng tay, không
  restart loop.
  Rotation không bao giờ xóa archive cũ nhất nếu nó còn chứa
  event exit chưa ack hoặc bằng chứng gap bất thường
  (`gap_seconds > 300`) chưa ack xong
  (`rotation_blocked_unacked`), và không xóa nếu việc xóa làm đầu
  chain còn lại dangling (`rotation_blocked_chain`); mọi từ chối đều
  zero-write và phải escalate cho người vận hành, không tự mất bằng
  chứng.

## Live decision (máy đọc)

`assess_liveness(path, now, probe)` trả dict JSON một dòng qua CLI
(exit 0 khi live, 2 khi không). **Chỉ live khi tất cả đúng**:

1. Ledger tồn tại, chain valid, đang ở run active.
2. Heartbeat tươi: `now - heartbeat_at` (hoặc `started_at` nếu chưa
   heartbeat) `<= 90` giây; stale > 90 giây, PID sống nhưng
   hung/không heartbeat, đều `heartbeat_stale` not-live/escalate.
3. Supervisor **và** child còn sống đúng process identity (probe
   `/proc` mặc định; identity mismatch = PID chết hoặc bị reuse,
   `supervisor_dead`/`child_dead`; probe lỗi = `probe_error`
   fail-closed, không exception thô).
4. Chain `start -> exit -> restart` không gap bất thường chưa ack:
   restart mở run hiện tại với `gap_seconds > 300` mà còn event chưa
   ack thì `abnormal_gap_unacked` (kịch bản VM restart).
5. Không restart loop: >= 5 restart trong 600 giây là
   `restart_loop` not-live dù heartbeat tươi.
6. Run chưa quá `max_runtime_seconds + 90` giây (`run_overdue`), đồng
   hồ không lệch ngược (`clock_skew`).

Decision kèm `deadman` máy đọc cho reader ngoài VM:
`{stale_threshold_seconds: 90, stale, action: none|escalate, reason}`
— heartbeat stale >90 giây hoặc mọi not-live/escalate đều
`action=escalate`, live/restart_pending là `none`. Ledger chỉ quyết
định; sender/host dead-man ngoài VM chưa wiring (residual dưới).

Ngoài live: `no_ledger`, `ledger_corrupt`, `supervisor_exited`, và
`restart_pending` (event exit sạch trong 90 giây chờ restart — vẫn
not-live nhưng chưa escalate). Mọi trạng thái not-live trừ
`restart_pending` đều `escalate=true`,
`hook_action=wake_and_escalate`.

**Hook 60 giây (spec cho wiring sau, slice này không wiring)**: mỗi
poll, hook đọc ledger + heartbeat của vai, chạy live decision; live
thì im lặng; not-live/escalate thì wake vai đó và báo Lead kèm
`reason`/`heartbeat_age_seconds`/`record_count` của decision; corrupt
thì không tự sửa/xóa ledger. Hook wake thành công không đổi decision
thành live — chỉ record `started`/`restarted` + heartbeat tươi +
identity sống trong ledger mới chứng minh được.

## Fault-injection đã phủ (52 test)

Kill child, timeout restart (+ timeout exit quá sớm bị reject), event
exit + restart + ack, VM restart gap 3600 giây chưa ack, corrupt giữa
file, truncated tail, blank line, duplicate supervisor (kể cả đua 8
tiến trình đúng một thắng), PID sống nhưng heartbeat stale/hung, PID
reuse identity mismatch, probe exception, restart loop 5 lần, backoff
dưới mức yêu cầu, rotation tại biên + retention, Flex-sized ledger >262144B
restart append ở cap mặc định 4MiB không rotate/xóa, cap warning
80% surface trong assess, rotation sau exit, heartbeat coalesce
khi segment đầy giữa run + reconcile dead-active/event-exit/ack
vượt cap không mất unacked, rotation không xóa bằng chứng chưa ack, concurrent append
16 heartbeat không rách dòng, malformed record mọi seam (missing/
extra/secret field, bool/float/NaN/Infinity/huge/âm, naive timestamp,
gap mismatch, same-identity restart, duplicate JSON key, list/dict
unhashable ở mọi field của cả 5 event type + corrupt-ledger
assess/CLI/append zero-write + validate missing/empty fail-closed),
process
identity thật trên `/proc` (spawn, kill, probe), CLI một dòng strict
JSON exit 0/2, backoff reset boot-change/healthy-run + chain reject
reset giả cùng boot, deadman stale>90 escalate/live none.

## Residual / chưa tuyên bố

- Autorestart/hook (event `gameplay-sentinel-restore-20261228-0809`):
  timeout là chu kỳ idle sạch, `required_backoff_seconds("timeout")`
  cap 0 giây (error/killed giữ 5..60 giây cap cứng); supervise tự restart sau
  exit 3 max-runtime không wake AI, hook 60 giây gọi canonical
  `hook-check.sh` enforce trước signal nên heartbeat stale >90 giây
  bị restart exit 10 hoặc BLOCKED exit 5 escalate, không im lặng.
- Wiring (event `gameplay-liveness-wiring-20261227-2358`):
  `watchdog.py` là writer duy nhất qua `append_record`
  (started/heartbeat<=30s/exited/acked/restarted+gap/backoff, ledger
  `~/.elementals-sentinel/liveness/<role>.jsonl`), run active đã chết
  chắc chắn được đóng `exited(killed, exit_at=heartbeat cuối)` trước
  `restarted`, append fail/corrupt là BLOCKED/escalate không xóa
  ledger không claim live; hook `check` assess read-only trước signal
  (`shadow` mặc định log-only, `enforce` opt-in từng vai sau
  shadow-canary Gameplay + QA verdict exact-head + Lead quyết).
  Chưa enforce toàn đội, chưa cài cho Flex, cron fallback giữ bật.
- Autostart/dead-man (event `gameplay-sentinel-autostart-20261228-0952`):
  `watchdog.py autostart` + backoff reset + `deadman` decision đã có
  trong code/test; đăng ký autostart ở runtime boot và sender
  dead-man ngoài VM (host độc lập đọc decision/GitHub, escalate khi
  VM chết) chưa wiring — cần quyết định Lead/Hào (host/secret/chi
  phí) rồi canary reboot thật từng vai. Cron fallback giữ bật,
  không tuyên bố durable wake.
- Probe identity hiện chỉ Linux `/proc`; nền tảng khác fail-closed
  (not-live) cho tới khi có probe tương đương được Lead giao.
- `flock` là khóa advisory POSIX: tiến trình không dùng thư viện này
  vẫn ghi đè được file — wiring production phải bảo đảm mọi writer
  đi qua `append_record`.
- Không tự merge/self-verdict; QA verdict exact-head trước merge.
  `official_percent` null/NOT_PUBLISHABLE; không merge PR #200/#293.
- Heartbeat coalesce at cap keeps the latest heartbeat fresh without growing the segment; exited/acked appends may exceed cap by a bounded amount so reconcile never deadlocks.
