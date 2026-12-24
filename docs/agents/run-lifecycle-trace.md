# Run lifecycle trace — validator/classifier (Issue #141)

docs_sync: updated

Module thuần `tools/lead_automation/run_lifecycle.py` + test
`tools/lead_automation/test_run_lifecycle.py`. Mục đích: phân biệt
bằng bằng chứng một lượt worker tự kết thúc, bị gián đoạn, mất
context, bị chặn hệ thống, hay còn chạy nhưng không hành động — nền
cho continuation/end-of-run gate. Slice này **chưa wiring production**
(không sửa watchdog/idle_guard/helper, không deploy/sync/trial/pilot);
QA verdict exact-head độc lập, Lead merge chỉ sau QA PASS.

## Schema record (bắt buộc đủ trường)

| Trường | Ý nghĩa |
|---|---|
| `event_id` | Định danh assignment, không đổi trong một trace |
| `work_key` | Khóa công việc, không đổi trong một trace |
| `role` | Vai worker, không đổi trong một trace |
| `run_id` | Định danh lượt chạy cụ thể |
| `fence` | Số nguyên dương, không giảm; tăng chỉ sau handoff/end/interrupted |
| `phase` | Một trong các phase hợp lệ dưới đây |
| `timestamp` | ISO-8601 có timezone (naive timestamp bị từ chối) |
| `wake_source` | Nguồn wake, ví dụ `hook-60s`, `cron-15m`, `manual` |
| `evidence` | Dict bằng chứng (progress/files/tests/next_step/…) |
| `next_deadline` | ISO-8601 có timezone; chỉ được `null` ở `done`/`blocked`/`run_end` |

Phase hợp lệ: `assigned`, `wake`, `claim`, `heartbeat_progress`,
`checkpoint`, `blocked`, `done`, `run_end`, `interrupted`,
`unknown_silence`. Trace phải bắt đầu bằng `assigned`/`wake`/`claim`.
Chuyển phase không nằm trong bảng transition của module (ví dụ
heartbeat trước claim, claim sau done, claim lần hai cùng run) bị từ
chối với mã `invalid_transition`.

## Validator (`validate_trace`)

Thuần, không I/O, không raise trên input hỏng; trả
`{"valid": bool, "errors": [{index, code, message}], "records": n}`
với mọi lỗi tìm thấy. Fail-closed với:

- thiếu/rỗng trường, phase lạ, timestamp/deadline hỏng hoặc thiếu
  timezone, `evidence` không phải dict, `fence` không phải số nguyên
  dương (kể cả `true`/`false`);
- `event_id`/`work_key`/`role` đổi giữa trace (`identity_mismatch`);
- timestamp lùi mà không có `timestamp_regression_reason` /
  `clock_skew_reason` ghi trong record/evidence;
- `run_end` sau `claim` mà chưa có `done`/`blocked`/handoff
  (`checkpoint` với `evidence.handoff=true`)
  → `run_end_without_terminal`;
- heartbeat/checkpoint rỗng: `heartbeat_progress` và `checkpoint`
  phải có ít nhất một bằng chứng `progress`/`files_changed`/
  `target_files`/`tests`/`test`/`next_step`/`checkpoint` không rỗng
  (hoặc `handoff=true` với checkpoint). `{"progress": false}`,
  `{"progress": 0}`, `evidence={}` hay evidence không liên quan
  (`{"foo": "bar"}`) không phải progress → `empty_heartbeat` /
  `empty_checkpoint`, không gia hạn lease, không tính
  `progress_ever` (claim + checkpoint rỗng + lease hết hạn là
  `claim_only_silence`). Lease heartbeat
  (`next_deadline - timestamp`) tối đa 300 giây;
- fence cũ (`stale_fence`), fence tăng khi chưa release
  (`fence_change_without_release`), hai run cùng sống — đặc biệt
  cùng fence (`duplicate_run_same_fence`/`duplicate_live_run`).
  Run mới chỉ hợp lệ sau `run_end`/`interrupted`/`done`/`blocked`/
  `unknown_silence`/handoff checkpoint, với fence cao hơn khi takeover.

## Classifier (`classify_trace(trace, now=None)`)

Trả `classification`, `valid`, `errors`, `reasons`, `last_phase`,
`lease_expired`, `records`. Không truyền `now` thì dùng timestamp
record cuối — im lặng chỉ suy từ record `unknown_silence`/
`interrupted`/`run_end` tường minh hoặc lease hết hạn tại `now`,
không tự bịa. Truyền `now` mà malformed/naive/thiếu timezone
(string hoặc datetime, CLI `--input` hay API) là fail-closed:
`interrupted_unknown` + mã lỗi `malformed_now`, `valid=false`
(CLI exit khác 0), không fallback lặng về timestamp record cuối
và không raise.

| Classification | Điều kiện |
|---|---|
| `completed` | Trace hợp lệ, terminal cuối là `done`, không resume sau đó |
| `blocked` | Trace hợp lệ, terminal cuối là `blocked`, không resume sau đó |
| `claim_only_silence` | Đã claim, chưa có progress có bằng chứng, lease hết hạn hoặc `unknown_silence` |
| `heartbeat_then_silence` | Đã có heartbeat/checkpoint có bằng chứng, rồi lease hết hạn hoặc `unknown_silence` |
| `run_ended_without_terminal` | `run_end` sau claim không có done/blocked/handoff |
| `interrupted_unknown` | `interrupted`, im lặng chưa claim, run_end chưa claim, hoặc trace hỏng/không hợp lệ |
| `healthy_working` | Trace hợp lệ, đang trong lease |

Trace hỏng không bao giờ đọc thành `healthy_working`/`completed`/
`blocked` (không báo giả DONE/BLOCKED hợp lệ, và DONE/BLOCKED qua
transition sai cũng không thành PASS). Heartbeat rỗng không tính là
progress: claim + heartbeat rỗng + im lặng vẫn là
`claim_only_silence`.

## Fault-injection đã phủ trong test

CLAIM rồi `run_end`; heartbeat rồi im lặng (lease hết hạn và
`unknown_silence` tường minh); duplicate run cùng fence; duplicate
live run fence cao hơn; stale fence; fence tăng chưa release;
timestamp out-of-order (có/không lý do); malformed trace/record/
timestamp/fence; DONE/BLOCKED hợp lệ không báo giả; heartbeat rỗng
và lease heartbeat >300 giây; identity drift; transition sai;
handoff + takeover fence cao hơn hợp lệ; input không bị mutate;
`now` malformed/naive (CLI + API, gồm datetime naive và kiểu lạ);
heartbeat `progress=false`/`0`; checkpoint rỗng/không liên quan
và checkpoint progress thật (QA FAIL PR #190 F1–F3).

Chạy local:

```bash
python3 tools/lead_automation/test_run_lifecycle.py
python3 tools/lead_automation/run_lifecycle.py --dry-run
python3 tools/lead_automation/run_lifecycle.py --benchmark
python3 tools/lead_automation/run_lifecycle.py --checksum
# hoặc phân loại trace JSON: {"trace": [...], "now": "ISO-8601"}
python3 tools/lead_automation/run_lifecycle.py --input trace.json
```

## Residual / ngoài scope slice này

- Workflow CI lead-automation chạy danh sách module unittest cố định
  và chưa gồm `test_run_lifecycle`; workflow không thuộc target_files
  của slice này nên không tự sửa — Lead/QA quyết wiring CI ở slice
  riêng. Test local đầy đủ là bằng chứng của slice này.
- Chưa wiring vào watchdog/continuation gate, chưa phát chuông từ
  trace, chưa deploy/sync bản local của vai nào.
