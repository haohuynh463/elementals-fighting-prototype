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
chuông, không đánh thức worker. Nối vào watchdog/coordinator sản xuất là
slice riêng (observability của Dev-Platform). Chưa QA PASS + merge + sync
thì không tuyên bố lớp incident treo-im-lặng đã đóng.
