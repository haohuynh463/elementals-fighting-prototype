# Emergency sentinel loop (tới 18:00 30/12/2026)

Mục đích: cắt độ trễ giao/nhận việc trong emergency mode mà không tốn token
poll và không thay fix wake bền (MuseKnock/Connection/hook vẫn sửa song song).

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

Event file `events-<role>.jsonl`: stdout supervisor ghi JSONL dưới
flock + fsync, mỗi event có `event_id` uuid chống trùng; ack qua
`acks-<role>.jsonl` (`watchdog.py ack --event-id <id>` hoặc `consume`),
unacked event wake lại ở lượt check sau, acked không wake lại; rotation
1 MiB keep 3, reader đọc file xoay cũ→mới; stdout thô của child chỉ vào
`sentinel-<role>.stdout.log`. Fault-injection:
`python3 test_watchdog.py` (16 ca: alive, kill/stale restart 1 lần,
duplicate lock, dead-again BLOCKED, corrupt exit 5 không restart, mạng
backoff+restart, token pending duplicate=0/missed=0, hook wake exit 10,
ack/consume, rotation, concurrent append 8×25, concurrent check đúng
1 restart). Chưa nhân rộng toàn đội trước QA verdict exact-head + Lead
merge; bản local pilot giữ rollback tới khi Lead ACCEPT.

## Flex + exact Atom allowlist (Issue #259)

`--role flex` watches agent-status token `f` (Content1 `c` unchanged),
bell `agent-events-flex`, hook `elementals-flex-signal`. Only exact Atom
URLs (`agent-status.atom`, own `agent-events-<role>.atom`; Lead: all role
bells) are allowed — query/userinfo/subdomain/redirect mutations deny
(`is_allowed_atom_url`). No shell/browser fallback.
