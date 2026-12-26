# STATUS/assignment consistency validator (Issue #259)

Validator fail-closed đối chiếu bản chụp STATUS Issue #15 với các
assignment canonical (comment ASSIGN của Lead) và trạng thái repo
quan sát được, để máy phát hiện STATUS bị ghi đè/lệch assignment
(incident Dev-Presentation bị ghi đè về `idle` sáng 26/12/2026)
thay vì dựa vào trí nhớ của AI. Slice này chỉ thêm validator +
test + tài liệu; validator không tự sửa STATUS/GitHub và chưa
wiring production, nên incident ghi đè STATUS vẫn mở cho tới khi
QA verdict PASS exact-head, Lead merge và bước wiring riêng (nếu
có) hoàn tất.

## Chạy

```bash
python3 tools/agents/status_assignment_consistency/validate_status_assignment_consistency.py \
  --file snapshot.json
# hoặc đọc snapshot JSON từ stdin khi không có --file
python3 tools/agents/status_assignment_consistency/test_validate_status_assignment_consistency.py
```

Kết quả là một dòng JSON ASCII-safe: `status` (`pass`/`fail_closed`),
`errors` (danh sách `{code, detail}` máy đọc được), `writes: 0`
(validator chỉ đọc), `seq`, `main`, `open_prs`, tóm tắt từng vai
và `active_assignments`. Exit code `0` chỉ khi nhất quán hoàn
toàn; input hỏng hoặc không nhất quán exit `2`, không traceback.

## Schema đầu vào

Một object JSON duy nhất, không trường thừa ở bất kỳ cấp nào:

```json
{
  "status": {
    "seq": 1260,
    "main": "4886102",
    "open_prs": 15,
    "roles": {
      "Dev-Presentation": {
        "state": "assigned",
        "event_id": "presentation-status-assignment-consistency-20261226-1305",
        "work_key": "presentation:infra:status-assignment-consistency:v1",
        "checkpoint": "2026-12-26T16:05:00+07:00",
        "deadline": "2026-12-26T20:05:00+07:00"
      }
    }
  },
  "assignments": [
    {
      "role": "Dev-Presentation",
      "event_id": "presentation-status-assignment-consistency-20261226-1305",
      "work_key": "presentation:infra:status-assignment-consistency:v1",
      "state": "assigned",
      "comment_id": 8086156620,
      "assigned_seq": 1260
    }
  ],
  "observed": {"main": "4886102161533a7f2954374f52b3568efa13c3bc", "open_prs": 15}
}
```

- `status.roles` phải có đúng 5 vai worker (Dev-Gameplay,
  Dev-Presentation, Dev-Platform, QA, Character/Content), mỗi vai
  một entry. Vai active (`assigned`, `pickup-late`, `claimed`,
  `working`, `long-running`, `blocked`, `needs-help`) phải có
  `event_id`/`work_key`/`checkpoint`/`deadline` hợp lệ; vai
  `idle`/`done` phải để các trường đó là `null`.
- `assignments[]` là các assignment canonical: `role`,
  `event_id`, `work_key`, `state`, `comment_id` (comment ASSIGN),
  `assigned_seq` (seq STATUS tại thời điểm giao) và
  `terminal_seq` tùy chọn (seq khi assignment kết thúc). Một
  assignment là *active* khi state thuộc nhóm active và không có
  `terminal_seq`.
- `observed` là `main`/`open_prs` quan sát tươi từ GitHub.
  `status.main` dạng rút gọn (7–40 hex) được coi là khớp
  `observed.main` đầy đủ khi là tiền tố của nhau.

## Luật kiểm tra và mã lỗi

Nhất quán assignment ↔ STATUS:

- `status_overwritten_or_stale`: vai có assignment active nhưng
  STATUS thiếu vai đó, hoặc state `idle`/`done`, hoặc
  `event_id`/`work_key` khác assignment active (kể cả bị thay
  bằng event cũ).
- `status_active_without_assignment`: STATUS active một
  `event_id` không có assignment active tương ứng cùng
  vai/`event_id`/`work_key`.
- `duplicate_active_event`: cùng `event_id` active cho hai vai.
- `duplicate_active_assignment`: cùng một vai có hai assignment
  active.
- `duplicate_active_work_key`: cùng một `work_key` active cho
  hai assignment (khác vai/`event_id`, kể cả STATUS khớp từng
  assignment). Assignment terminal cùng `work_key` với assignment
  active mới là retry hợp lệ, không lỗi.
- `status_seq_before_assigned_seq`: `status.seq` nhỏ hơn
  `assigned_seq` của một assignment active hoặc terminal
  (STATUS cũ hơn lệnh giao).
- `status_seq_before_terminal_seq`: `status.seq` nhỏ hơn
  `terminal_seq` của một assignment terminal (snapshot khẳng
  định assignment kết thúc ở seq tương lai chưa tới).
  `terminal_seq == status.seq` và `assigned_seq == status.seq`
  là biên hợp lệ.
- `main_mismatch` / `open_prs_mismatch`: STATUS lệch
  `observed`.
- `invalid_checkpoint` / `invalid_deadline` /
  `deadline_not_after_checkpoint`: timestamp sai định dạng,
  thiếu múi giờ, hoặc `deadline <= checkpoint`.

Fail-closed đầu vào (mọi lỗi đều exit `2`, `writes: 0`):

- JSON hỏng (`invalid_json`), trùng key ở bất kỳ cấp nào
  (`duplicate_key`), `NaN`/`Infinity`/số thập phân/số nguyên
  khổng lồ (`invalid_number`), nesting quá sâu
  (`nesting_too_deep`), non-UTF8 (`invalid_encoding`), rỗng
  (`empty_input`), quá lớn (`input_too_large`), không đọc được
  (`unreadable_input`), tham số CLI sai (`invalid_arguments`).
- Số âm/không nguyên/bool ở `seq`/`open_prs`/`comment_id`/
  `assigned_seq`/`terminal_seq` (`invalid_seq`,
  `invalid_open_prs`, `invalid_comment_id`,
  `invalid_assigned_seq`, `invalid_terminal_seq`); `main` không
  phải hex thường 7–40 ký tự (`invalid_main`).
- Vai lạ/sai hoa thường (`unknown_role`), state lạ
  (`unknown_state`), thiếu vai (`missing_role`), chuỗi rỗng/
  khoảng trắng thừa/ký tự điều khiển/định dạng ở
  `event_id`/`work_key` (`invalid_event_id`,
  `invalid_work_key`), mảng/object sai kiểu (`invalid_type`),
  trường thiếu/thừa (`missing_field`/`unknown_field`).
- Trùng `comment_id` (`duplicate_comment_id`), assignment active
  mang `terminal_seq`
  (`active_assignment_with_terminal_seq`),
  `terminal_seq < assigned_seq`
  (`terminal_seq_before_assigned_seq`), vai `idle`/`done` vẫn
  mang event/checkpoint/deadline
  (`inactive_role_with_active_*`).

## Cách Lead dùng

1. Trước khi giao việc: dựng snapshot từ STATUS hiện tại +
   assignment canonical đang active + `main`/`open_prs` quan sát
   tươi; chạy validator, chỉ giao khi `pass` (STATUS chưa bị ghi
   đè lệch assignment đang chạy).
2. Sau khi ghi STATUS/ASSIGN: dựng lại snapshot gồm assignment
   mới (`assigned_seq` = seq STATUS mới) và chạy lại; `pass`
   mới coi là giao việc đã ghi nhất quán. `fail_closed` kèm
   `status_overwritten_or_stale` nghĩa là bản ghi STATUS vừa
   viết đã làm mất/thay assignment active — sửa STATUS từ
   assignment canonical rồi kiểm lại, không giao chồng.

## Giới hạn

- Validator chỉ kiểm snapshot tường minh được cấp; nó không tự
  đọc GitHub, không tự sửa STATUS/GitHub (`writes: 0`) và không
  thay QA verdict exact-head.
- Chưa wiring vào đường ghi STATUS production thì incident ghi
  đè STATUS vẫn mở: validator phát hiện lệch khi được chạy,
  chưa ngăn được bản ghi sai ngay tại thời điểm ghi.
- Snapshot sai nguồn (assignment canonical thiếu/cũ) cho kết quả
  theo đúng đầu vào đó; độ tươi của `observed` và tính đầy đủ
  của `assignments[]` là trách nhiệm của người dựng snapshot.
- `docs_sync: updated` — tài liệu này đi cùng code trong cùng
  PR; README của tool chỉ pointer về đây.
