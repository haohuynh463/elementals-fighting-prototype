# Lead-comment duplicate audit validator (Issue #259)

Validator fail-closed audit comment điều phối trên một bản chụp
(snapshot) tường minh, để máy phát hiện Lead/worker comment trùng
hoặc thiếu bước thay vì AI tự nhớ (incident: nhiều lượt Lead song
song đăng ACCEPT/ASSIGN/PING trùng). Slice này chỉ thêm validator
+ test + tài liệu; validator không tự gọi GitHub, không sửa
comment/STATUS và chưa wiring production, nên incident
duplicate-comment vẫn mở cho tới khi QA verdict PASS exact-head,
Lead merge và bước wiring riêng (nếu có) hoàn tất.

## Chạy

```bash
python3 tools/agents/lead_comment_audit/validate_lead_comment_audit.py \
  --file snapshot.json
# hoặc đọc snapshot JSON từ stdin khi không có --file
python3 tools/agents/lead_comment_audit/test_validate_lead_comment_audit.py
```

Kết quả là một dòng JSON: `status` (`pass`/`fail_closed`),
`errors` (danh sách `{code, detail}` máy đọc được), `writes: 0`
(validator chỉ đọc), `comments`, `events` và `ping_cooldown_s`
đã dùng. Exit code `0` chỉ khi nhất quán hoàn toàn; input hỏng
hoặc không nhất quán exit `2`, không traceback.

## Schema đầu vào

Một object JSON duy nhất, không trường thừa ở bất kỳ cấp nào:

```json
{
  "ping_cooldown_s": 180,
  "comments": [
    {
      "id": 8086531556,
      "created_at": "2026-12-26T13:25:35+07:00",
      "author_role": "Lead",
      "kind": "assign",
      "event_id": "presentation-lead-comment-duplicate-audit-20261226-1326",
      "work_key": "presentation:infra:lead-comment-duplicate-audit:v1"
    },
    {
      "id": 8086755285,
      "created_at": "2026-12-26T13:38:07+07:00",
      "author_role": "Dev-Presentation",
      "kind": "claim",
      "event_id": "presentation-lead-comment-duplicate-audit-20261226-1326",
      "work_key": "presentation:infra:lead-comment-duplicate-audit:v1"
    }
  ]
}
```

- `ping_cooldown_s` (tùy chọn, mặc định `180`): khoảng cách tối
  thiểu tính bằng giây giữa hai PING liên tiếp cùng `event_id`.
  Phải là số nguyên `>= 0`; bool/float/âm bị từ chối.
- `comments[]` (bắt buộc): mỗi comment gồm `id` (số nguyên
  `> 0`; bool/float/âm bị từ chối), `created_at` (ISO-8601 có
  `T` và múi giờ), `author_role` (một trong `Lead`,
  `Dev-Gameplay`, `Dev-Presentation`, `Dev-Platform`, `QA`,
  `Character/Content`, `Flex`; chữ ký comment của Flex là
  `Worker Đa Nhiệm` cũng được chấp nhận và chuẩn hoá thành
  `Flex`, để snapshot producer dùng tên nào cũng không bị
  `unknown_role` oan — QA FAIL 8169945683, Issue #315), `kind` (một trong `assign`, `claim`,
  `heartbeat`, `done`, `blocked`, `accept`, `ping`, `verdict`,
  `decision`), `event_id` (token không rỗng, không ký tự
  điều khiển/format) và `work_key` tùy chọn (cùng luật token).
  Thiếu trường, thừa trường, sai kiểu mảng/object đều
  fail-closed.

## Luật nhất quán

Thứ tự canonical là thứ tự `id` comment tăng dần.

- Trùng `assign`/`claim`/`done`/`accept` cùng `event_id` là lỗi
  (`duplicate_assign`/`duplicate_claim`/`duplicate_done`/
  `duplicate_accept`). `ping` cùng `event_id` chỉ hợp lệ khi
  hai ping liên tiếp cách nhau `>= ping_cooldown_s` giây, ngược
  lại `ping_cooldown_violation`. Nhiều `heartbeat`/`blocked`/
  `verdict`/`decision` cùng event không tự nó là lỗi trùng.
- `claim`/`heartbeat`/`done`/`blocked`/`accept`/`ping`/`verdict`
  cho event chưa có `assign` là lỗi `<kind>_without_assign`;
  xuất hiện trước `assign` (id nhỏ hơn) là `<kind>_before_assign`.
  `decision` được miễn vì quyết định xếp hàng có thể nhắc việc
  tương lai chưa assign.
- `done` không có `claim` trước đó: `done_before_claim`.
  `accept` trước cả `done` lẫn `verdict`:
  `accept_before_done_or_verdict`.
- Hai `assign` khác `event_id` nhưng cùng `work_key` trong khi
  assign trước còn active (chưa có `done`/`blocked`/`accept`
  của event đó tại hoặc trước assign sau):
  `duplicate_active_work_key`. Assign lại cùng `work_key` sau
  khi event trước đã done/blocked/accept là hợp lệ.
- Trùng `id` comment: `duplicate_comment_id`. `created_at`
  giảm khi xếp theo `id`: `created_at_decreases_by_id`.
- `verdict` mà `author_role` không phải `QA`: `verdict_not_qa`.
- Cùng `event_id` nhưng nhiều `work_key` khác nhau:
  `work_key_mismatch`.

## Mã lỗi schema/parse

`invalid_type`, `missing_field`, `unknown_field`, `invalid_id`,
`invalid_ping_cooldown_s`, `invalid_created_at`, `unknown_role`,
`unknown_kind`, `invalid_event_id`, `invalid_work_key`,
`too_many_comments`, và ở tầng parse: `empty_input`,
`invalid_encoding` (không phải UTF-8), `input_too_large`,
`nesting_too_deep`, `duplicate_key`, `invalid_number`
(NaN/Infinity/float/số nguyên quá lớn), `invalid_json`,
`unreadable_input`, `invalid_arguments`. Mọi lỗi đều cho một
dòng JSON `status: fail_closed`, `writes: 0`, exit `2`.

## Cách Lead chạy và giới hạn

Trước mỗi ACCEPT/ASSIGN, Lead dựng snapshot từ comment của Issue
điều phối canonical (hiện là Issue #259) — mỗi comment đã phân
loại `kind`/`author_role`/`event_id`/`work_key` — rồi chạy
validator trên snapshot đó; chỉ đăng ACCEPT/ASSIGN mới khi kết
quả `pass`, hoặc ghi rõ lỗi validator báo vào quyết định của
mình. Validator chỉ đọc snapshot được đưa vào: nó không tự gọi
GitHub, không tự phân loại nội dung comment thô, không sửa
comment/STATUS và không tự chặn comment trùng tại thời điểm
đăng. Chưa wiring production thì không tuyên bố incident
duplicate-comment đã đóng; việc phân loại comment thô thành
`kind`/`event_id` vẫn là bước của Lead/helper phía ngoài, và
snapshot thiếu comment sẽ cho kết quả thiếu tương ứng (ví dụ
`claim_without_assign` khi snapshot cắt mất ASSIGN) nên Lead
phải đưa snapshot đủ cửa sổ event đang xét.

## Docs-sync

Tài liệu này và `tools/agents/lead_comment_audit/README.md` đi
cùng code trong cùng PR; PR body ghi đúng một dòng
`docs_sync: updated`.
