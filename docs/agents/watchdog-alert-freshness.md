# Watchdog alert freshness validator (Issue #259)

Validator fail-closed phân loại một watchdog alert là `actionable`,
`stale_replay`, `superseded` hay `inconsistent` **trước khi** Lead
ping/báo, để alert cũ bị replay không gây ping/báo trùng. Incident
thật 2026-12-26: hook `watchdog_silent` giao Lead lúc 13:56+07 nhưng
payload `checked_at` 07:18+07, `status_seq` 1131, trong khi STATUS
tươi đã ở seq 1281 — alert cũ suýt gây ping/báo trùng.

> Giới hạn: đây chỉ là **cổng phân loại trên snapshot tường minh**.
> Validator không gọi GitHub, không ghi gì (`writes: 0`) và **chưa
> được wiring vào hook production**; chừng nào hook/watchdog chưa gọi
> validator này trước khi ping thì incident stale-hook vẫn mở. PR này
> không tuyên bố đã sửa production.

## Schema snapshot

Một JSON object duy nhất, không có khóa thừa ở bất kỳ cấp nào:

```json
{
  "alert": {
    "checked_at": "2026-12-26T07:18:00+07:00",
    "status_seq": 1131,
    "reason": "watchdog_silent",
    "alerts": [
      {"alert_key": "presentation-silent", "event_id": "example-event-1"}
    ]
  },
  "current": {
    "checked_at": "2026-12-26T13:56:00+07:00",
    "status_seq": 1281,
    "active_event_ids": ["example-event-1"]
  },
  "max_alert_age_s": 900
}
```

- `checked_at` bắt buộc ISO-8601 **có timezone** (`Z` hoặc offset);
  timestamp thiếu timezone, có khoảng trắng bao quanh hoặc không
  parse được đều invalid.
- `status_seq` là số nguyên không âm; `bool` thay `int`, số âm, số
  quá lớn đều invalid.
- `reason`, `alert_key`, `event_id` là token không rỗng, không chứa
  khoảng trắng/ký tự điều khiển/format.
- `alert.alerts` không rỗng; `alert_key` trùng nhau là invalid.
- `current.active_event_ids` không rỗng, không trùng, mọi phần tử là
  token; rỗng/trùng/sai kiểu đều invalid (fail-closed thay vì đoán
  "không còn event nào active").
- `max_alert_age_s` tùy chọn, mặc định `900`, số nguyên trong
  `[1, 2592000]`.
- Unknown/missing field ở mọi cấp đều fail-closed.

## Phân loại (xác định, theo thứ tự)

1. **`inconsistent`** — fail-closed, exit 2, không bao giờ actionable:
   `alert.status_seq > current.status_seq`
   (`alert_seq_ahead_of_current`) hoặc `alert.checked_at` sau
   `current.checked_at` (`alert_checked_at_in_future`, alert ghi
   tương lai bất thường).
2. **`stale_replay`** — `alert.status_seq < current.status_seq`
   (`seq_behind`) hoặc tuổi alert
   `current.checked_at - alert.checked_at` lớn hơn `max_alert_age_s`
   (`age_exceeded`). Tuổi đúng bằng `max_alert_age_s` chưa stale.
   Stale thắng superseded: alert cũ của event đã hết active vẫn báo
   `stale_replay` kèm cả hai lý do seq/age nếu có.
3. Còn lại (seq bằng hiện hành, còn trong hạn): từng item là
   **`superseded`** khi `event_id` không còn trong
   `current.active_event_ids`, **`actionable`** khi còn. Phân loại
   tổng là `actionable` khi có ít nhất một item actionable (kèm
   `actionable_alert_keys`), ngược lại `superseded`.

Chỉ `actionable` mới được Lead ping/báo. `stale_replay` và
`superseded` là kết quả hợp lệ của validator (exit 0, `status: pass`,
`actionable: false`) — validator chạy đúng, alert chỉ là không còn
giá trị hành động.

## Đầu ra và mã thoát

- Một dòng JSON duy nhất trên stdout, luôn có `writes: 0`, không
  traceback trong mọi trường hợp.
- Snapshot hợp lệ: exit 0, `status: pass`, `errors: []`,
  `classification`, `actionable`, `alert_status_seq`,
  `current_status_seq`, `alert_age_s`, `max_alert_age_s`, danh sách
  `alerts` kèm phân loại từng item, `actionable_alert_keys`,
  `reasons`.
- Input invalid/inconsistent: exit 2, `status: fail_closed`,
  `actionable: false`, `errors` với `code` ổn định (ví dụ
  `duplicate_key`, `invalid_number`, `invalid_encoding`,
  `nesting_too_deep`, `unknown_field`, `missing_field`,
  `invalid_status_seq`, `invalid_checked_at`, `duplicate_alert_key`,
  `duplicate_active_event_id`, `invalid_active_event_ids`).

Fault-injection đã bao phủ: JSON corrupt, duplicate key,
`NaN`/`Infinity`/float, nesting sâu, non-UTF8, huge-int,
bool-thay-int, timestamp thiếu timezone/lùi (alert sau current),
alert trùng `alert_key`, `active_event_ids` trùng/rỗng/sai kiểu,
input quá lớn/rỗng, file không đọc được, tham số CLI sai, và
mutation fuzz xác định (seed cố định) khẳng định không crash, không
false-actionable.

## Ca kiểm chứng chính

- Ca thật đã ẩn danh hoá: alert `status_seq` 1131 / `checked_at`
  07:18 so với current seq 1281 / 13:56 → `stale_replay`
  (`seq_behind` + `age_exceeded`), exit 0, không actionable.
- Alert cùng seq, trong 60 giây, event còn active → `actionable`.

## Chạy

```bash
python3 tools/agents/watchdog_alert_freshness/validate_watchdog_alert_freshness.py --file snapshot.json
python3 tools/agents/watchdog_alert_freshness/test_validate_watchdog_alert_freshness.py
```

Không truyền `--file` thì đọc snapshot từ stdin.

## Việc còn lại ngoài slice này

Wiring validator vào hook/watchdog production (gọi trước khi
ping/báo, ghi `classification`/`reasons` vào log/alert) là event
riêng do Lead giao sau QA verdict exact-head + merge; tới lúc đó
incident stale-hook vẫn mở và Lead vẫn phải đối chiếu
`checked_at`/`status_seq` của payload với STATUS tươi bằng tay.

## Wiring canary (Issue #259)

`tools/agents/watchdog_alert_freshness/build_canary.py` sinh snapshot
từ input thật: payload `pending-hao-alerts` JSON (`checked_at`,
`status_seq`, `reason` tùy chọn, `alerts[]` với `alert_key`/`event_id`;
field thừa được bỏ qua) cộng STATUS tươi (parse `agent-status: seq=`,
`updated:`, mọi `event_id:<token>` thành `active_event_ids`), rồi chạy
validator thật trên snapshot đó. Đầu ra một dòng JSON duy nhất, luôn có
`canary: true`, `production_closed: false`, `writes: 0`; exit 0 khi
snapshot hợp lệ (mọi phân loại), exit 2 fail-closed khi input hỏng
hoặc snapshot inconsistent, không traceback.

Fault-injection của canary (`test_build_canary.py`): actionable tươi;
`stale_replay` do tuổi > 900 giây và do seq tụt; `superseded` khi event
không còn active; `alert_key` trùng fail-closed (canary không tự
dedupe, để validator từ chối); `checked_at` tương lai và seq vượt
current là `inconsistent`; STATUS thiếu seq/active event, alerts rỗng,
pending JSON corrupt/trùng khóa đều fail-closed.

Canary chứng minh đường input chạy thật đầu-cuối, nhưng **chưa
production-closed**: hook/watchdog production vẫn chưa gọi canary này
trước khi ping/báo và chưa ghi `classification`/`reasons` vào
log/alert. Tới khi wiring thật đó land kèm QA verdict exact-head,
incident stale-hook vẫn mở.
