# Animation-gate manifest validator

Owner: Character/Content. Issue: #141
(`content-animation-gate-validator-20261226-0919`).
Expiry/review: khi QA chốt tập state/fps/canvas chính thức cho animation
thật, hoặc khi identity-lock của 5 nhân vật (prep PR #248) thay đổi
khiến `identity_lock_ref` cũ không còn đúng — lúc đó sửa schema + fixture
+ tài liệu này trong cùng PR, không nới validator lặng lẽ.

## Enforcement point

QA chạy validator này **trước khi xem preview animation** và trước khi
ghi verdict cho bất kỳ PR animation nào kèm manifest. Manifest không qua
validator (exit khác 0) thì dừng ở đó: trả lại cho owner sửa hồ sơ, không
xem preview, không verdict dựa trên khai báo hỏng. Validator qua không
thay thế QA visual gate: nó chỉ kiểm hồ sơ khai báo, không kiểm pixel,
không kiểm frame có thật sự vẽ tay hay đúng identity — phần đó vẫn là
verdict thị giác độc lập của QA và preview của Hào.

```bash
python3 tools/agents/animation_gate/animation_gate_validator.py <manifest.json>
python3 -m unittest tools/agents/animation_gate/test_animation_gate_validator.py
```

Kết quả in ra một JSON `{"ok": bool, "errors": [{code, path, message}]}`;
exit 0 khi hợp lệ, exit 2 khi sai (kể cả file thiếu, UTF-8 hỏng, JSON
corrupt, trùng key JSON, hằng NaN/Infinity, trường sai kiểu như
`spec_profile` không phải chuỗi — không bao giờ traceback). Fixture tối
thiểu hợp lệ:
`tools/agents/animation_gate/fixtures/valid_animation_manifest.json`.

## Schema (schema_version 1, strict)

Trường lạ, trường thiếu, sai kiểu đều fail-closed. Bool không được tính
là số, số không được tính là khai báo bool.

| Trường | Quy tắc |
|---|---|
| `schema_version` | số nguyên `1` |
| `animations` | list không rỗng; cặp `(character, state)` không trùng |
| `character` | một trong `Rion`, `Kael`, `Selene`, `Raka`, `Doro` |
| `state` | một trong `idle`, `walk`, `attack`, `skill`, `ultimate`, `hit`, `death` |
| `fps` | số hữu hạn dương trong khoảng float hữu hạn (số nguyên cực lớn như `10^400` bị từ chối fail-closed, không crash); nếu khai `spec_profile: "red_metal"` thì đúng `12` |
| `spec_profile` | tùy chọn; chuỗi duy nhất hiện tại `red_metal`, giá trị lạ/sai kiểu (list/dict/null/số) bị từ chối fail-closed |
| `canvas` | đúng `{"width": 256, "height": 256}` |
| `pivot` | đúng `{"x": 128, "y": 240}` |
| `baseline_y` | đúng `240` |
| `identity_lock_ref` | chuỗi không rỗng trỏ tới identity-lock của nhân vật |
| `frames` | list không rỗng |
| `frames[].path` | path tương đối POSIX đuôi `.png`; cấm tuyệt đối/drive/backslash, thành phần rỗng/`.`/`..`, và trùng path trong cùng animation |
| `frames[].hand_drawn` | bắt buộc `true` |
| `frames[].tween` | bắt buộc `false` |
| `frames[].transform_deform` | bắt buộc `false` (cấm stretch/scale/flip/rotate/warp frame cũ) |
| `frames[].feet_grounded` | bắt buộc khai báo bool (`true`/`false` tùy frame, ví dụ frame bay của ultimate khai `false`) |

## Giới hạn

- Chỉ kiểm manifest khai báo: không mở file frame, không kiểm pixel,
  palette, số đo hay độ mượt giữa các frame.
- `hand_drawn`/`tween`/`transform_deform` là khai báo của owner; validator
  bắt khai báo sai/thiếu, không chứng minh được quá trình vẽ.
- Chưa vẽ art chính thức theo manifest này cho tới khi QA visual gate
  PASS và Hào duyệt preview; `official_percent` giữ `null`.
