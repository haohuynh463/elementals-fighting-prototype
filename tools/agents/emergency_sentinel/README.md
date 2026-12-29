# Emergency sentinel loop (tới 18:00 02/01/2027)

Mục đích: cắt độ trễ giao/nhận việc trong emergency mode mà không tốn token
poll và không thay fix wake bền (MuseKnock/Connection/hook vẫn sửa song song).

Deadline hạ tầng canonical: **2027-01-02T18:00:00+07:00** — lần nới
duy nhất (quyết định của Hào 21:16+07 ngày 27/12/2026, Lead ASSIGN
8122439983 trên Issue #259), hạn cuối cùng, không nới thêm. Emergency
mode kéo dài tới hạn mới hoặc cổng PASS thật, giới hạn cứng giữ nguyên.
Mốc trung gian muộn nhất: 12:00 ngày 29/12/2026 critical PR
#299/#300/#301 QA PASS/merge/sync/canary + Flex/Content canary; 18:00
ngày 30/12/2026 freeze manifest/bắt đầu trial unknown; 18:00 ngày
31/12/2026 kết luận trial/sửa lỗi; 18:00 ngày 01/01/2027 kết luận
pilot 20 lượt đầu; 18:00 ngày 02/01/2027 pilot chạy lại nếu cần + QA
chốt `official_percent` hoặc FAIL.

## Cách chạy (mỗi AI, trong lượt dài của chính mình)

Khi idle/chờ CI/chờ QA, hoặc ngay sau DONE/verdict thay vì kết thúc lượt:

```bash
python3 sentinel.py --role <lead|gameplay|presentation|platform|qa|content> \
  --poll-seconds 20 --max-runtime-seconds 1500
```

- Script thường poll Atom GitHub 20s (ETag/304), stdout im lặng khi không đổi.
- Worker chỉ thức khi token vai mình trong `agent-status` đổi sang giá trị
  nonzero mới; Lead thức khi bất kỳ `agent-events-<role>` đổi head.
- Exit 0 = có event: xử lý ngay (CLAIM/ACCEPT/giao việc kế), xong lại chạy
  sentinel. Exit 3 = hết 25 phút không event: chạy lại ngay, ghi mốc restart.
  Exit 4 = đã có sentinel khác của vai này: dừng bản trùng, không xử lý event.
  Exit 5 = lỗi mạng 8 lần/backoff: báo BLOCKED_SYSTEM kèm output, cron/hook
  fallback vẫn đỡ.
- Singleton flock + state bền + seen-set: restart/replay cùng token
  không xử lý trùng; token được cấp lại sau khi về 0 hoặc sau token khác
  là assignment mới và phải wake lại. State sai kiểu/hỏng: exit 5
  fail-closed (không busy-spin, không fake event), báo BLOCKED_SYSTEM.
- Không chạy sentinel song song lúc đang code/review tích cực (không cần,
  tránh chiếm lượt); chỉ chạy ở điểm chờ. Không bỏ heartbeat/DONE schema.

## Đo bắt buộc mỗi vai

Ghi vào heartbeat/DONE kế tiếp: `sentinel_started_at`, `sentinel_returned_at`,
`exit_code`, `polls`, `event_key`, `assign_at->claim_at` hoặc
`done_at->lead_accept_at`. Timeout lượt dài chưa biết: pilot 15 phút trước,
sống đủ 2 vòng mới nâng 25 phút; lượt chết giữa sentinel = mẫu timeout, ghi
mốc cuối, hook/cron fallback đỡ, không tuyên bố 24/7.

## Token

Poll = 0 token model. Mỗi vòng sentinel trả 1 JSON ~110 byte. Chi phí thật là
model xử lý lại context khi vòng kết thúc: 25 phút/vòng = ~58 vòng/ngày/AI.
Worker context 20–60k: ~1,2–3,5 triệu token input/ngày nếu tính đủ context
mỗi vòng (cache có thể giảm, chưa đo); so với wake mỗi phút 28,8–86,4 triệu.
Lead context ~150k: ~8,6 triệu/ngày. Event thật vẫn tốn xử lý như thường.

## Rollback

Hết deadline/đạt 100% hoặc duplicate/timeout vượt ngưỡng: dừng sentinel,
trở lại hook/cron/MuseKnock/Connection như bình thường. Sentinel không tính
là bằng chứng fix wake bền; pilot 20 sạch phải ghi wake_source=sentinel riêng.


## Canonical distribution

Canonical repo path: `tools/agents/emergency_sentinel/sentinel.py`.
Verify `manifest.json` sha256/bytes before installing to
`~/.elementals-sentinel/sentinel.py`. If the repo file or manifest cannot be
read, or checksum differs, report BLOCKED_SYSTEM and do not run a substitute.
Do not copy the script from an Issue comment.

## Anti-flap (Issue #259)

Atom feed có thể replay title cũ (seq lùi, ví dụ `s1637 p=X -> s1635 p=0
-> s1637 p=X`) làm wake trùng một assignment. Sentinel chống flap bằng
identity `(role, token, seq)` lưu bền trong state:

- Snapshot seq nhỏ hơn `max_seq` đã xử lý là stale replay: bỏ qua, không
  prune seen/reset baseline/emit; đếm `metrics.suppressed_stale`.
- Seq reset hợp lệ: token nonzero chưa từng emit, giữ nguyên 2 poll liên
  tiếp ở seq đã lùi, được chấp nhận là reset (re-base `max_seq`, đếm
  `metrics.seq_resets`) và wake — không bị `max_seq` cũ chặn vĩnh viễn.
  Blip 1 poll không wake; poll stale xen kẽ (seen/recent/zero/baseline)
  phá vỡ chuỗi 2 poll liên tiếp, pending bị xoá.
- Cùng token cấp lại với seq tiến (sau 0 hoặc token khác) là assignment
  mới và wake ngay, kể cả trong 600 giây; không suppress mù theo token.
  Replay cùng token ở seq không tiến hơn seq lúc emit bị suppress.
  Equal seq nhưng token khác vẫn wake.
- Rearm tường minh: `python3 sentinel.py --role <role> --rearm-key
  '<role>|<token>'` ghi marker `sentinel-<role>.rearm`; lần thấy key kế
  tiếp wake bất kể replay seq; marker bị consume ở mọi wake/sighting
  của key đó nên replay sau đó không force wake lần hai. Title thiếu token của vai hoặc token rỗng (`p=`) là no-op thật:
  không wake, không prune seen/reset baseline, không consume rearm
  marker (key snapshot chỉ là baseline đã nhớ, không phải sighting),
  không xác nhận pending seq reset và không tăng `max_seq` (title
  không mang thông tin token; token hợp lệ seq thấp hơn tới sau do
  Atom flap/replay không bị coi stale, wake ngay poll đầu thay vì
  phải qua đường seq reset 2 poll; token hợp lệ seq tiến sau missing
  cũng wake; replay token đã emit vẫn bị suppress như thường).
- Lead không có seq nên giữ cửa sổ suppress 600 giây; clock skew lùi
  không kéo dài suppress.
- State corrupt (kể cả metrics sai kiểu, pending count bool/âm,
  max_seq/recent seq âm): exit 5 fail-closed + ghi
  `sentinel-<role>.error.json`
  trace. Supervisor phải surface BLOCKED_SYSTEM, không restart-loop im
  lặng; hook fallback cứu trong lúc sửa/xoá state.
- Mất state khi token đang chờ: lần chạy đầu lấy token hiện tại làm
  baseline (không wake); hook 60s + STATUS #15 là đường phục hồi.

Bảng contract 8 ca (wake/no-wake, mỗi ca có regression test trong
`test_sentinel.py`):

| # | Ca | Kết quả |
|---|----|---------|
| 1 | Missing token (title không có token của vai) | no-wake, marker giữ nguyên, không tăng `max_seq` |
| 2 | Empty token (`p=`) | no-wake, marker giữ nguyên, không tăng `max_seq` |
| 1b | Missing/empty seq cao, rồi token hợp lệ seq thấp hơn | wake poll đầu (không stale, không cần seq reset) |
| 1c | Missing token, rồi token hợp lệ seq tiến | wake |
| 3 | Rearm ở baseline + sighting thật | wake đúng 1 lần |
| 4 | Rearm consume | marker bị xoá khi wake, replay không force lần hai |
| 5 | Token reuse, seq tiến | wake (assignment mới) |
| 6 | Equal seq, token khác | wake |
| 7 | Seq reset, token mới giữ 2 poll liên tiếp | wake, re-base `max_seq` |
| 8 | Corrupt state | exit 5 + error trace, không fake event |

Fault-injection: `python3 test_sentinel.py` (mock feed, không mạng thật)
gồm flap quan sát thật, A-B-A, equal-seq, seq reset, token reuse/rearm,
restart, mất state, corrupt state, Sentinel chết/hook cứu, timeout
restart, clock skew. Chưa nhân rộng trước QA verdict exact-head.

## Watchdog + event file (Issue #259)

`watchdog.py supervise` chạy `sentinel.py` canonical làm child và ghi
`heartbeat-<role>.json` atomic mỗi 10 giây (supervisor/child PID, mốc
start/heartbeat, baseline/title, sentinel sha256, restarts_used); flock
`watchdog-<role>.lock` chống chạy trùng. Hook 60 giây gọi
`timeout 10 python3 watchdog.py check --role <role>` trước signal thường
(flock chờ tối đa 5 giây). Heartbeat stale sau 90 giây hoặc PID chết:
restart tối đa 1 lần trong cửa sổ 300 giây, ghi `restart.jsonl`
(timestamp, nguyên nhân, old/new PID, kết quả); chết lại trong cửa sổ
hoặc state corrupt: exit 5, ghi `BLOCKED_SYSTEM-<role>.json`, không
restart. Lỗi mạng `error_budget`: trace + backoff 30 giây + 1 restart
trong ngân sách.

Exit semantics của `check` (nguồn duy nhất, hook bám theo):
0 = Sentinel khỏe, không restart, hook đi tiếp signal thường, 0 token;
10 = đã restart thành công/đang restart hoặc có unacked event cần wake,
hook wake đúng một lần; 5 = corrupt/invalid state hoặc hết ngân sách
restart, không restart, BLOCKED_SYSTEM + trace, hook wake;
4 = lỗi tạm thời lock/duplicate/timeout, backoff + trace, hook đi tiếp
signal, không bị chặn vô hạn.

`watchdog.py autostart` là entrypoint sau boot (event
`gameplay-sentinel-autostart-20261228-0952`): cùng quyết định
alive/restart idempotent như `check` nhưng restart thành công exit 0
không wake AI (restart event `wake=false`), pending wake event để
nguyên chưa ack cho hook/model (missed=0), trace restart từ trước boot
hiện tại (`btime` trong `/proc/stat`) không chặn lần start đầu sau VM
reboot (PID reuse/dead-again của thế hệ VM cũ bị bỏ qua); BLOCKED vẫn
exit 5 + wake event escalate. Backoff reset: restart sau khi
boot-identity đổi trả 0 giây (downtime VM đã là backoff, không cộng
thêm backoff), sau run khỏe >=300 giây chỉ trả bước đầu 5 giây;
crash loop cùng boot/run ngắn giữ exponential 5,10,20,40,60 cap
cứng 60 giây (cùng contract watchdog killed-child, Issue #315
cycle 4; cap 300 giây cũ đã bỏ). Đăng ký
autostart với runtime boot + sender dead-man ngoài VM nằm ngoài file
này (quyết định Lead/Hào về host/secret); cron fallback giữ BẬT tới
khi canary reboot thật đạt, không tuyên bố durable wake.

Event file `events-<role>.jsonl`: stdout supervisor ghi JSONL dưới
flock + fsync, mỗi event có `event_id` uuid chống trùng; ack qua
`acks-<role>.jsonl` (`watchdog.py ack --event-id <id>` hoặc `consume`),
unacked event wake lại ở lượt check sau, acked không wake lại; restart-on-event (Issue #315, FI matrix 8170847733 Case 1-5): child exit 0 event thì supervise append đúng 1 wake event rồi tự rearm ngay (fresh detached supervise, baseline đã advance nên token không replay), không chờ ack/model; check thấy dead + unacked thì restart TRƯỚC rồi wake cùng event_id (unacked không chặn liveness), alive + unacked wake exit 10; restart sau exit_reason=event không tiêu dead_again budget (kill 80s sau vẫn restart), trace/guard/backoff từ boot cũ bị reset theo boot_epoch, nhưng crash loop thật (error_budget/killed/same-key event replay >=3/300s) vẫn BLOCKED fail-closed, event exit không reset crash budget; rotation
1 MiB keep 3, reader đọc file xoay cũ→mới; stdout thô của child chỉ vào
`sentinel-<role>.stdout.log`. Fault-injection:
`python3 test_watchdog.py` (47 ca: alive, kill/stale restart 1 lần,
duplicate lock, dead-again BLOCKED, corrupt exit 5 không restart, mạng
backoff+restart, token pending duplicate=0/missed=0, hook wake exit 10,
ack/consume, rotation, concurrent append 8×25, concurrent check đúng
1 restart, ledger wiring event+ack/heartbeat assess live/kill+restart
gap-backoff/corrupt zero-write/duplicate supervisor/enforce
restart_pending+corrupt+stale, autostart sau boot bỏ trace
pre-boot/duplicate idempotent/pending event missed=0/boot parser). Chưa nhân rộng toàn đội trước QA
verdict exact-head + Lead merge; bản local pilot giữ rollback tới khi
Lead ACCEPT.

### Liveness ledger wiring (Issue #259, event gameplay-liveness-wiring-20261227-2358)

`watchdog.py` là writer duy nhất của liveness ledger
`<state-dir>/liveness/<role>.jsonl` (mặc định
`~/.elementals-sentinel/liveness/<role>.jsonl`): `supervise` append
`started`/`heartbeat` (mỗi `--ledger-heartbeat-s`, mặc định 20 giây,
bắt buộc `<=30`)/`exited`/`restarted` (gap + backoff xác định, chờ
backoff trước khi spawn) và đường `ack` append `acked`, luôn qua
`ledger.append_record` — không ghi file trực tiếp. Run trước còn
`active` mà supervisor+child đã chết chắc chắn (identity probe) thì
supervise mới đóng bằng `exited(killed, exit_at=heartbeat cuối)` rồi
`restarted` với gap là cận dưới thật; identity còn sống là duplicate
supervisor, từ chối không ghi. Append fail/ledger corrupt/identity
không đọc được: BLOCKED_SYSTEM + event escalate, không xóa/sửa ledger,
không claim live. Mỗi run một tiến trình supervisor (restart
`error_budget` spawn supervise mới) vì chain reject `restarted` cùng
supervisor identity.

`check` (hook 60 giây) assess read-only trước signal thường.
`--ledger-mode shadow` (mặc định): ghi ledger + assess chỉ log trong
output `liveness`, exit semantics cũ giữ nguyên — Gameplay
shadow-canary trước. `enforce`: live đi đường alive thường;
`restart_pending` im lặng có giới hạn (cửa sổ assess 90 giây, sau đó
`supervisor_exited` escalate); corrupt/restart-loop/gap bất thường
chưa ack/clock-skew/probe-error là BLOCKED wake không restart;
check lặp lại khi blocked cùng reason chưa ack trả lại cùng
`event_id` exit 5, không append/wake trùng — sau ack mới escalate
lại nếu lỗi còn;
stale/dead/exited/no-ledger đi đường restart cũ kèm
reason/age/record_count trong output. `off` tắt wiring. Cron fallback
giữ bật tới khi canary đạt + QA verdict exact-head + Lead quyết
enforce từng vai; rollback là về `shadow`/`off` + signal cũ, giữ file
ledger làm bằng chứng.

## Durable supervision (`supervisor.py`, Issue #259)

`watchdog.py supervise` là lớp in-turn/hook-check (heartbeat 10 giây,
event/ack file, tối đa 1 restart `error_budget` trong ngân sách, event
trả về model rearm; timeout max-runtime exit 3 tự restart supervise
mới không wake AI/không wake event, ledger
`exited(timeout) -> restarted` backoff 0 vì timeout là chu kỳ idle
sạch; child bị kill/crash thì surface `child_exit`, không tự
restart). Hook 60 giây phải gọi canonical `hook-check.sh` (watchdog
`check --ledger-mode enforce`) trước signal thường: heartbeat
stale >90 giây/PID chết bị phát hiện tại đây, restart một lần exit 10
wake model hoặc BLOCKED exit 5 escalate; alive/restart_pending exit 0
đi tiếp signal, transient exit 4 đi tiếp và poll sau thử lại. `supervisor.py` là lớp durable/startup bổ sung, không thay
watchdog và không sửa `sentinel.py` (anti-flap/baseline giữ nguyên):
nó giữ sentinel sống qua wrapper/process chết, VM restart/replacement
và crash loop có giới hạn. Hai lớp không được supervise cùng
role/state-dir cùng lúc: supervisor thấy watchdog heartbeat còn tươi
(<90 giây) với PID watchdog còn sống và đúng cmdline thì fail-closed
`duplicate_watchdog_supervise_active`. Cmdline đọc rỗng ngay sau
`Popen` (race vừa exec) được retry có giới hạn (20 lần x 0,05 giây);
sau retry cmdline vẫn rỗng/chưa xác minh mà heartbeat còn tươi và
PID còn sống thì fail-closed exit 5
`duplicate_watchdog_identity_unverified`, không bao giờ proceed với
identity chưa xác minh. Cmdline không rỗng và không phải
`watchdog.py` là PID tái sử dụng/heartbeat cũ đã xác minh: proceed
như cũ. Sentinel flock là chốt chặn cuối (child thứ hai exit 4).

```bash
# In-turn wake model: exit 0 khi có event, model xử lý rồi chạy lại.
python3 supervisor.py --role <role> --state-dir ~/.elementals-sentinel

# Kiểm tra liveness máy đọc được (không kill process nào):
python3 supervisor.py --role <role> --check-status
# exit 0 running, 3 missing/stale-dead, 5 corrupt/stranger PID.
# Status corrupt (pid bool/float/string/huge-int, heartbeat_at sai
# kiểu/NaN, baseline seq âm/sai kiểu/Infinity, trường lạ/thiếu trường
# writer luôn ghi như schema/state/started_at/heartbeat_at/baseline,
# state ngoài enum starting/running/restarting/event/fail_closed/
# stopped/stopped_max_cycles, timestamp date-only/naive/far-future
# không timezone, duplicate JSON key): exit 5, đúng một dòng strict
# JSON (allow_nan=False), không traceback, không echo giá trị corrupt
# nguyên văn. Pending event lúc downtime với state corrupt fail-closed
# corrupt_supervisor_status, không proceed nuốt event.

# Đo overhead ghi status:
python3 supervisor.py --role <role> --state-dir <tmp> --benchmark-status 50
```

- Singleton flock `supervisor-<role>.lock` (trùng: exit 4) + PID
  identity `supervisor-<role>.pid.json` (pid/role/started_at/cmd
  fingerprint). PID cũ đã chết: recovery. PID còn sống nhưng cmdline
  không phải supervisor của vai này (PID bị tái sử dụng/process lạ):
  fail-closed exit 5, không bao giờ kill process lạ. Orphan sentinel
  child của supervisor bị kill -9 chỉ bị terminate khi identity khớp
  cả pid lẫn cmdline `sentinel.py` + role.
- `supervisor-<role>.status.json` ghi atomic (tmp + fsync +
  `os.replace`) tối đa mỗi `--heartbeat-seconds` (mặc định 30 giây):
  `role`, `pid`, `child_pid`, `started_at`, `heartbeat_at`,
  `last_poll_at` (mtime của sentinel state), `baseline`
  (`key`/`seq`/`token_present`/`key_sha256_12`, token Atom công khai,
  không chứa secret), `state`, `restart_count`,
  `crash_restart_count`, `last_error`, `last_exit_code`,
  `overhead_ms`/`overhead_max_ms` đo thật mỗi lần ghi.
- Restart policy: exit 0 event dừng (hoặc `--restart-on-event` cho
  systemd, baseline đã tiến nên không replay); exit 3 timeout rearm;
  exit 4 duplicate và exit 5 `invalid_state` fail-closed không
  restart; exit 5 network `error_budget`, exit code lạ và child bị
  signal kill (kể cả kill -9) restart với exponential backoff
  (mặc định base 2 giây, cap 60 giây) tối đa 5 crash restart trong
  600 giây, vượt ngân sách thì fail-closed `crash_loop` exit 6.
  Mọi start/stop/restart/recovery/fail_closed ghi trace JSONL
  `supervisor-<role>.trace.jsonl` (role/baseline/restart_count/lý do,
  không secret, không raw stderr của child).
- Recovery: sentinel state bị xoá (mô phỏng VM replacement) nhưng
  status còn baseline thì supervisor seed lại sentinel state từ
  baseline đó trước khi start child: token đổi trong downtime wake
  đúng 1 lần, token không đổi không replay. Baseline đã tiến trong
  lúc không có supervisor giao event (killed giữa child event và ghi
  status) thì pending event được emit đúng 1 lần. Mất toàn bộ runtime
  file thì baseline seed `<role>|__recovery_unknown__`: token nonzero
  đầu tiên wake 1 lần (missed=0; chống CLAIM trùng là việc của CLAIM
  dedupe, không tuyên bố duplicate wake=0 trong ca mất trắng này).
  Status/sentinel state corrupt: fail-closed exit 5, giữ nguyên file
  hỏng làm bằng chứng, không seed đè, không restart-loop.
- Fault-injection: `python3 -m unittest test_supervisor.py` (23 ca:
  duplicate supervisor/watchdog, stale/stranger PID, corrupt
  status/state, crash-loop budget, network restart, kill/kill -9
  child, kill -9 supervisor + orphan replacement, recovery seed
  token đổi/không đổi, pending event, mất trắng runtime, heartbeat
  atomic/bounded, check-status, systemd unit).

### Install / enable / rollback (systemd user service)

Chưa deployed cho tới khi sync exact-bytes/checksum theo
`manifest.json` + canary thật từng vai; các bước dưới là runbook,
không phải bằng chứng đã chạy trên máy của vai nào.

```bash
mkdir -p ~/.elementals-sentinel ~/.config/systemd/user
# Sync sentinel.py + supervisor.py canonical vào ~/.elementals-sentinel,
# verify sha256/bytes theo manifest.json trước khi chạy.
python3 ~/.elementals-sentinel/supervisor.py --role <role> \
  --print-systemd-unit > ~/.config/systemd/user/elementals-sentinel-<role>.service
systemctl --user daemon-reload
systemctl --user enable --now elementals-sentinel-<role>.service
python3 ~/.elementals-sentinel/supervisor.py --role <role> --check-status
```

Unit dùng `--restart-on-event` + `Restart=on-failure` +
`StartLimitBurst=5`/`StartLimitIntervalSec=600`: event được ghi vào
status/trace và sentinel tiếp tục poll assignment kế; systemd tự nó
không wake model, wake vẫn qua sentinel in-turn hoặc hook/cron đọc
status/event. Rollback: `systemctl --user disable --now
elementals-sentinel-<role>.service`, xoá unit, `daemon-reload`, trở
lại watchdog/hook/cron; giữ nguyên state dir (baseline/seen) để không
replay assignment cũ, chỉ xoá state khi Lead chỉ định và ghi trace.

## Flex + exact Atom allowlist (Issue #259)

`--role flex` watches agent-status token `f` (Content1 `c` unchanged),
bell `agent-events-flex`, hook `elementals-flex-signal`. Only exact Atom
URLs (`agent-status.atom`, own `agent-events-<role>.atom`; Lead: all role
bells) are allowed — query/userinfo/subdomain/redirect mutations deny
(`is_allowed_atom_url`). No shell/browser fallback.

## Self-supervision: bounded kill-9 restart (Issue #315)

Root cause measured 2026-12-29 (Flex): child lived ~181s, exited -9 for
the 11th consecutive time, supervisor PID changed at every restart, gap
718–720s. `sentinel.py` was a child poller only, so restart waited for an
external check + dead-again/backoff. Who sends SIGKILL is still unknown.

```bash
python3 ~/.elementals-sentinel/sentinel.py --role <role> --supervise-self
python3 ~/.elementals-sentinel/sentinel.py --role <role> --supervise-self --detach
```

`--supervise-self` owns the child lifecycle: flock singleton (duplicate
supervisor exit 4, no spawn), bounded backoff 5s doubling cap 60s on
abnormal exit (killed/error), healthy >=300s resets, clean rc3 timeout
restarts at 0 backoff, heartbeat `sentinel-<role>.supervisor.json`,
trace `sentinel-<role>.restart.jsonl` with measured `gap_seconds`,
crash-loop >=5 abnormal/600s or invalid state = exit 5 BLOCKED trace.
`--detach` uses `start_new_session`. Hook/cron fallback stays on; Flex
sync/canary after QA PASS + Lead merge is a separate owner step.
