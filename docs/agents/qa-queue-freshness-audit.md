# QA-queue freshness audit validator (Issue #259)

Validator fail-closed kiểm tra độ tươi của hàng QA exact-head: Lead ghi
hàng đợi verdict kèm `expected_head` cho từng PR, nhưng ghi chép đó cũ
đi lặng lẽ khi vòng sửa đẩy head mới (mẫu PR #253 đổi head sau khi queue
đã ghi head cũ), PR bị đóng/merge, hoặc CI chạy lại. Validator nhận một
snapshot tường minh và phát hiện queue ghi head cũ / CI không còn khớp
bằng máy, thay vì Lead/QA tự nhớ.

- Code: `tools/agents/qa_queue_freshness/validate_qa_queue_freshness.py`
- Builder canary: `tools/agents/qa_queue_freshness/build_snapshot.py`
- Test: `tools/agents/qa_queue_freshness/test_validate_qa_queue_freshness.py`,
  `tools/agents/qa_queue_freshness/test_build_snapshot.py`
- docs_sync: updated (file này + README của tool trong cùng PR)

## Cách chạy

```bash
python3 tools/agents/qa_queue_freshness/validate_qa_queue_freshness.py --file snapshot.json
# hoặc: cat snapshot.json | python3 tools/agents/qa_queue_freshness/validate_qa_queue_freshness.py
python3 -m unittest discover -s tools/agents/qa_queue_freshness -p 'test_*.py' -v
```

Output đúng một dòng JSON, luôn có `writes: 0`. Exit `0` chỉ khi hàng
đợi tươi/nhất quán; mọi snapshot invalid/stale/inconsistent exit `2`
kèm danh sách `errors` với `code` ổn định, không traceback.

## Khi nào Lead chạy

- Trước mỗi lần giao QA verdict cho PR đầu hàng: snapshot queue hiện
  tại + trạng thái PR/check quan sát tươi; chỉ giao khi exit `0`.
- Sau mỗi DONE vòng sửa (head mới): cập nhật `expected_head` của PR đó
  trong queue rồi chạy lại; `stale_head`/`stale_check_head` nghĩa là
  queue còn ghi head cũ, phải sửa queue trước khi giao QA.
- Khi CI chạy lại hoặc PR đổi trạng thái mergeable/draft.

## Schema snapshot đầu vào

```json
{
  "observed_main": "<sha 40 hex thường>",
  "queue": [
    {"position": 1, "pr": 242, "expected_head": "<sha 40 hex>",
     "state": "active"}
  ],
  "pull_requests": [
    {"pr": 242, "state": "open", "merged": false, "draft": false,
     "head": "<sha 40 hex>", "base": "main", "mergeable": true}
  ],
  "checks": [
    {"pr": 242, "head": "<sha 40 hex>", "name": "Docs Sync",
     "status": "completed", "conclusion": "success",
     "completed_at": "2026-12-26T13:00:00+07:00"}
  ],
  "required_checks": ["Docs Sync"]
}
```

- `queue[].state`: `active|queued|waiting|ready`; mọi entry đều phải có
  `expected_head` hợp lệ (SHA đầy đủ 40 ký tự hex thường).
- `pull_requests[].state`: `open|closed`; `merged`/`draft` là boolean;
  `mergeable` là boolean hoặc `null` (chưa biết → fail
  `mergeable_unknown`); `base` là tên branch hoặc SHA. Base cũ hơn
  `observed_main` không tự nó là stale (PR rẽ nhánh từ main cũ là bình
  thường) nên validator không so `base` với `observed_main`.
- `checks[].status`: `queued|in_progress|completed|waiting|requested|pending`;
  `conclusion`: `null` khi chưa completed, ngược lại một trong
  `success|failure|neutral|cancelled|skipped|timed_out|action_required|stale|startup_failure`;
  `completed_at` là timestamp ISO-8601 có múi giờ khi completed, `null`
  khi chưa. Hai trường phải nhất quán với `status`.
- `required_checks` (tùy chọn): tên check bắt buộc phải có ở
  `expected_head` cho mọi PR trong queue. Không khai báo thì mỗi PR
  trong queue vẫn phải có ít nhất một check ở `expected_head`.
- Trường lạ/thiếu, kiểu sai (bool/float/âm ở `pr`/`position`, chuỗi
  rỗng/control/format chars), JSON hỏng, duplicate key, NaN/Infinity,
  số nguyên quá lớn, nesting quá sâu, timestamp sai/thiếu múi giờ,
  state/conclusion lạ: tất cả fail-closed.

## Quy tắc tươi/nhất quán

- `position` duy nhất, liên tục từ 1, thứ tự mảng khớp position tăng
  dần; PR không trùng trong queue.
- Mọi PR trong queue phải có quan sát `pull_requests` tương ứng, và
  không quan sát thừa PR ngoài queue; PR trong queue không được
  closed/merged/draft/không mergeable.
- `expected_head` phải bằng head quan sát (`stale_head` nếu lệch);
  check của PR trong queue phải thuộc đúng `expected_head`
  (`stale_check_head` nếu thuộc head khác).
- Nhiều check cùng tên ở cùng head: bản `completed_at` mới nhất quyết
  định; success cũ không che failure mới, và rerun còn pending cũng
  fail (`check_pending`) dù đã có success cũ. Hai kết luận khác nhau
  tại cùng `completed_at` mới nhất là `ambiguous_check_result`.
- Kết luận mới nhất khác `success` là `check_not_success`; thiếu check
  bắt buộc là `missing_required_check`.

## Mã lỗi ổn định

Parse/schema: `empty_snapshot`, `invalid_json`, `duplicate_key`,
`invalid_number`, `nesting_too_deep`, `invalid_utf8`,
`unreadable_snapshot`, `snapshot_too_large`, `invalid_arguments`,
`missing_field`, `unknown_field`, `invalid_type`, `invalid_value`,
`invalid_string`, `invalid_sha`, `invalid_timestamp`, `unknown_value`,
`duplicate_required_check`.

Queue/PR: `duplicate_queue_pr`, `duplicate_queue_position`,
`queue_position_gap`, `queue_order_mismatch`, `queue_pr_missing`,
`pull_request_not_in_queue`, `duplicate_pull_request`, `pr_closed`,
`pr_merged`, `pr_draft`, `pr_not_mergeable`, `mergeable_unknown`,
`inconsistent_pr_state`, `stale_head`.

Checks: `check_pr_not_in_queue`, `stale_check_head`,
`missing_required_check`, `check_pending`, `check_not_success`,
`ambiguous_check_result`, `inconsistent_check`.

## Wiring canary (2026-12-27, Issue #259)

`build_snapshot.py` sinh snapshot từ observation dạng GitHub REST
(queue đã ghi kèm `expected_head`, payload PR mở, check-runs theo PR)
để Lead chạy tay/canary qua kênh đã xác thực của mình (Composio MCP);
builder không mạng, không secret, không ghi, không tự sửa
`expected_head` thiếu/lệch, không bỏ pending rerun, không đoán
`mergeable: null` — các tín hiệu đó giữ nguyên để validator
fail-closed. Observation duplicate-key/NaN/float, queue trùng PR,
thiếu quan sát PR/check, PR ngoài queue: exit `2`, không traceback.

```bash
python3 tools/agents/qa_queue_freshness/build_snapshot.py --file observation.json \
  | python3 tools/agents/qa_queue_freshness/validate_qa_queue_freshness.py
```

Bằng chứng canary trên main `c2c7344`: hàng thật PR #280/#281/#282
sinh từ dữ liệu PR mở/check tươi bị chặn đúng
(`check_not_success` docs-sync PR #281), tập sẵn sàng PR #280/#282
pass exit `0`; fault-injection stale head / pending rerun mới hơn
success / mergeable null / duplicate key đều exit `2` đúng mã.
Đây là wiring canary, chưa có hook production trong luồng giao việc
của Lead.

## Giới hạn

Validator chỉ đọc snapshot được cấp: không tự gọi GitHub, không sửa
queue/STATUS, không merge, không verdict. Độ tươi của kết quả phụ
thuộc độ tươi của snapshot đầu vào. Builder ở trên mới là wiring
canary chạy tay; chưa có hook production (Lead tự chạy trước mỗi lần
giao QA và sau mỗi DONE fix, theo mục trên) thì không tuyên bố
incident stale-queue đã đóng — bước đó riêng, sau QA verdict
exact-head + merge của slice canary này.
