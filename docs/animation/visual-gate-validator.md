# Visual-gate validator — hồ sơ design sheet 5 nhân vật

- event_id: `content-visual-gate-validator-20261226-0900`
- work_key: `content:art:visual-gate-validator:v1`
- Issue: #141; ASSIGN 8081961883; owner: Character/Content
- Căn cứ schema: `docs/animation/design-sheet-prep-5chars.md` (PR #248,
  chờ QA queue khi validator này được viết) — identity-lock, số đo và
  palette chuẩn bị của Rion/Kael/Selene/Raka/Doro.
- Trạng thái: công cụ kiểm tra hồ sơ, **không phải art chính thức** và
  không thay QA visual gate của con người. `official_percent` giữ null;
  PR #200 không merge trước khi Hào duyệt preview.

## Enforcement point

QA chạy validator trên file JSON hồ sơ design sheet **trước khi xem
preview**: hồ sơ fail thì trả lại ngay kèm JSON lý do, không tốn lượt
xem hình; hồ sơ pass mới vào QA visual gate (đếm tay/chân/khớp trên
hình thật, silhouette 25%, identity bất đối xứng đúng phía). Validator
không tự tuyên bố art đạt, không tự verdict PR của Character/Content.

```bash
python3 tools/agents/visual_gate/visual_gate_validator.py <profile.json>
# exit 0: {"ok": true, "characters": [...5 tên...], "errors": []}
# exit 2: {"ok": false, "characters": [...], "errors": ["<lý do>", ...]}
python3 tools/agents/visual_gate/test_visual_gate_validator.py
```

Fixture hợp lệ tối thiểu:
`tools/agents/visual_gate/fixtures/valid_5chars.json`.

## Schema strict (schema_version 1)

Top-level chỉ có `schema_version: 1` và `characters` (đúng 5 nhân vật
Rion/Kael/Selene/Raka/Doro, không thiếu/thừa/trùng). Mỗi nhân vật chỉ
có các trường sau, trường lạ/thiếu đều fail-closed:

| Trường | Quy tắc |
|---|---|
| `name` | Một trong 5 tên identity-lock |
| `identity_lock_ref` | Đúng canonical ref của chính nhân vật: `docs/animation/design-sheet-prep-5chars.md#<tên viết thường>` (vd Rion → `#rion`); trỏ sang nhân vật khác, sai hoa/thường anchor, thiếu anchor hay chuỗi tự do đều fail |
| `canvas` | Đúng `{"width": 256, "height": 256}` |
| `pivot` | Đúng `{"x": 128, "y": 240}` |
| `baseline_y` | Đúng `240` |
| `views` | Đúng 6 góc theo thứ tự `front`, `three_quarter_left`, `left`, `three_quarter_right`, `right`, `back` (thiếu/sai/trùng/sai thứ tự đều fail) |
| `hands` | `fist`, `open`, `weapon_grip` đều `true` |
| `feet_grounded` | `true` (đế chân bám baseline) |
| `palette_hex` | Danh sách không rỗng, mỗi màu `#RRGGBB`, không trùng (không phân biệt hoa/thường) |
| `measurements` | `height_px`, `shoulder_width_px`, `hip_width_px`, `leg_length_px` là int dương (bool bị từ chối), lệch tối đa 2px so với số đo identity-lock trong prep PR #248 |
| `checklist` | `arms_count: 2`, `legs_count: 2`, `fingers_per_hand: 5`, `joints_checked: true`, `thumb_side_correct: true`, `no_third_limb: true` |

File không đọc được, JSON hỏng, profile không phải object, hoặc JSON
có **khóa trùng ở bất kỳ cấp nào** (top-level lẫn nested, vd
`"schema_version": 999, "schema_version": 1` hay canvas
`"width": 999, "width": 256`) đều exit 2 kèm JSON lý do
(fail-closed, không đoán; parser dùng `object_pairs_hook` reject
duplicate key thay vì lấy giá trị cuối).

## Owner / expiry

- Owner: Character/Content. QA là người gọi validator ở visual gate;
  Lead merge PR sau QA verdict độc lập exact-head.
- Expiry/review: khi QA visual gate chốt palette/số đo thật trên bản
  vẽ, hoặc khi prep PR #248 bị QA/Lead sửa identity-lock — cập nhật
  `LOCKED_MEASUREMENTS` + fixture + tài liệu này trong cùng PR và ghi
  event mới, không tự đổi identity/tỉ lệ đã chốt.
- Giới hạn còn lại: validator kiểm tra hồ sơ khai báo, không kiểm tra
  pixel thật; khai đúng mà vẽ sai vẫn bị QA visual gate bắt ở bước xem
  hình. Chưa vẽ design sheet/splash/idle chính thức trong slice này.
