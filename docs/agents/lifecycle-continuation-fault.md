# Lifecycle continuation fault-injection (Issue #141)

docs_sync: updated

Module thuần `tools/agent_observability/continuation_fault.py` + test
`tools/agent_observability/test_continuation_fault.py`. Mục đích: tìm
đoạn lượt chạy dừng sau CLAIM/heartbeat bằng state machine xác định,
thay vì báo "im lặng" chung chung. Slice này **chưa wiring production**
(không sửa watchdog/helper/coordinator đang chạy, không deploy/sync/
trial/pilot); QA verdict exact-head độc lập, Lead merge chỉ sau QA PASS.
Nguyên nhân nội bộ không có trong trace thì ghi `unknown`, không suy diễn.

## State machine

```text
assigned -> claimed -> working -> checkpoint -> done | blocked
                     \-> waiting_dependency -/
```

- Im lặng tính từ event *có tiến triển thật* gần nhất: CLAIM, hoặc
  heartbeat/checkpoint có `progress_fingerprint` mới. Heartbeat rỗng
  bị từ chối (`empty_heartbeat`); heartbeat trùng fingerprint hoặc bị
  dedupe chặn (`heartbeat_suppressed`) không reset đồng hồ im lặng —
  dedupe không che được stall, và stall đó được gọi đúng tên
  `dedupe_blocked_heartbeat`, segment `heartbeat`.
- Dừng sau CLAIM → `stalled_after_claim` (segment `claim`); dừng sau
  heartbeat/checkpoint → `stalled_after_heartbeat`. Ngưỡng im lặng
  300 giây (`HEARTBEAT_DEADLINE_S`).
- Chờ dependency: heartbeat khai `waiting_dependency` kèm `blocker`
  (hoặc fingerprint) và `dependency_deadline` có timezone là
  `waiting_dependency` khỏe tới deadline đó, watchdog không ping/
  takeover. Thiếu deadline hoặc thiếu bằng chứng chờ thì fail-closed
  (`waiting_dependency_without_deadline` /
  `waiting_dependency_without_evidence`); `dependency_deadline` phải
  ở tương lai so với event khai chờ
  (`dependency_deadline_not_future`); quá deadline →
  `dependency_overdue` và quay lại thang ping/takeover. Gia hạn chờ
  bằng cùng fingerprint không phải tiến triển: không reset ngân
  sách ping/đồng hồ im lặng và không kéo dài `dependency_deadline`,
  nên renew lặp lại không đậu vô hạn qua cả 2 ping (QA FAIL PR #230
  exact-head `50395be`, verdict 8071754119).
- DONE thiếu `acceptance_map` thật → `done_missing_acceptance_map`,
  không đọc thành `completed`; kiểm tra đệ quy nên giá trị lồng rỗng
  (`{"a": {"b": []}}`), list rỗng hay chuỗi toàn khoảng trắng cũng
  fail-closed. BLOCKED thiếu `blocker` → `blocked_missing_blocker`.
  Timestamp naive/hỏng, event ghi thời điểm tương lai so với `now`
  (`future_timestamp:<index>` — claim/heartbeat tương lai không đọc
  thành healthy với silence âm), fence không phải số nguyên dương
  (kể cả `true`), timestamp lùi, CLAIM trùng, heartbeat trước CLAIM,
  event sau terminal đều fail-closed thành `invalid_trace` +
  `escalate`, không đọc thành healthy.

## Watchdog: ping tối đa 2 lần, rồi takeover có fence

- Mỗi đợt im lặng (silence episode) watchdog ping tối đa
  `MAX_PINGS = 2` lần, cách nhau tối thiểu 180 giây
  (`ping_too_soon` / `ping_budget_exceeded` nếu vi phạm). Tiến triển
  thật reset ngân sách ping.
- Chỉ khi cả 2 ping không được trả lời bằng tiến triển,
  `watchdog_action = takeover` và `takeover_event()` mới cấp event
  takeover với `fence + 1`. Takeover trước khi hết ngân sách ping bị
  từ chối (`takeover_before_ping_budget`, `takeover_event()` trả
  `None`) để không tranh ownership với owner có thể còn sống.
- Sau takeover, owner cũ bị fence: heartbeat/DONE từ run/fence cũ bị
  ghi `stale_fence:<kind>` + `fenced_stale_owner`, không đổi state của
  owner mới. Takeover lần hai trong cùng đợt bị từ chối vì owner mới
  bắt đầu đợt im lặng mới — không có hai ownership cùng lúc.
- Mọi classification không-terminal đều có `watchdog_action` +
  `next_deadline` xác định; không trạng thái nào treo vô hạn.

## Fault-injection

`run_fault_injection()` / `python3 tools/agent_observability/continuation_fault.py --self-test`
chạy 11 scenario có tên: healthy CLAIM→heartbeat→checkpoint→DONE, dừng
sau CLAIM, dừng sau heartbeat, chờ dependency trong/quá deadline,
dedupe chặn heartbeat, 2 ping rồi takeover fence, BLOCKED terminal,
gia hạn chờ trùng fingerprint giữ nguyên takeover, heartbeat tương
lai, DONE `acceptance_map` lồng rỗng.
Unit test (`python3 -m unittest tools/agent_observability/test_continuation_fault.py`,
30 test) bao thêm: heartbeat rỗng/trùng fingerprint, reset ngân sách
ping khi có tiến triển, gia hạn chờ trùng/mới fingerprint, deadline
chờ không ở tương lai, claim/heartbeat tương lai, DONE
`acceptance_map` lồng rỗng/list rỗng/whitespace, ping thứ 3, ping quá
gần, takeover sai fence, owner cũ viết tiếp sau takeover, CLAIM trùng,
DONE/BLOCKED thiếu bằng chứng, timestamp/`now`/fence hỏng.

## Chưa tuyên bố

Chưa wiring vào watchdog/helper production, chưa có bằng chứng
production rằng ping/takeover chạy đúng thang này ngoài trace mô
phỏng; cần QA PASS exact-head + Lead merge + sync bản deployed +
fault-injection production riêng mới được tính là cổng hạ tầng đạt.

## End-of-run / stale-CLAIM enforcement (2026-12-26)

Continuation failure (run stops after CLAIM/heartbeat without
PR/DONE/BLOCKED) now has a deterministic gate:
`tools/agent_observability/stale_gate.py` (Lead ASSIGN
8078987362; QA SG-1..SG-13, DONE 8079282446). It replays the two
verified cases — Dev-Platform 02:00:41 heartbeat-then-vanish and
QA 02:57:52 CLAIM-then-silence — and catches both inside the QA
windows (ping1 within 60s after the 300s stale threshold, max 2
pings per fence, escalate + takeover fence, fallback dedupe
never silent on a stale CLAIM). This slice itself is evidence:
the 06:26:13 one-line ACK+CLAIM 8078995142 produced no trace
for >900s and the 06:42 cron fallback took over with heartbeat
8079356826 instead of dedupe-exiting. Not closed until QA PASS
exact-head + Lead merge + deployed sync checksum/dry-run +
production evidence; process/pilot/breaker gates remain open.
