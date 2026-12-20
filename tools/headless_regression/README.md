# Headless regression (Issue #28)

Hạ tầng smoke/regression tối thiểu để QA có verdict độc lập, lặp lại được
trước khi tách `scripts/main.gd`. Runner import project, load main scene
(`main.tscn`) bằng Godot headless, rồi kiểm tra các marker khai báo trong
`tests/headless/cases.json`. Không đổi gameplay/cân bằng.

## Chạy local (một lệnh)

Cần Godot 4.3 và Python 3:

```bash
python3 tools/headless_regression/run_headless_regression.py --godot /path/to/Godot_v4.3-stable_linux.x86_64
```

Nếu `godot`/`godot4` đã có trên `PATH` hoặc biến môi trường `GODOT_BIN` đã
được đặt thì bỏ `--godot`. Runner tự giải nén `assets.tar.gz.b64` (qua
`tools/unpack_assets.py`) chỉ khi chưa có PNG asset nào trong cây thư mục;
dùng `--skip-unpack` để tắt, `--skip-import` để bỏ bước `--import` khi đã
import trước đó.

## Chạy trên CI

Workflow `.github/workflows/headless-regression.yml` chạy trên `push` vào
`main`, mọi `pull_request`, và `workflow_dispatch`. Workflow tải Godot
4.3-stable (cùng nguồn với `android-ci.yml`), chạy đúng lệnh ở trên và upload
artifact `headless-regression-logs-<sha>` chứa log thô để QA đối chiếu.
Workflow Android hiện tại không bị sửa.

## Đọc kết quả

- Mỗi case in một dòng `[PASS]`/`[FAIL] <case_id>: <mô tả>`.
- Dòng cuối: `[HEADLESS_REGRESSION] PASS|FAIL <passed>/<total> cases`.
- Exit code: `0` = pass toàn bộ, `1` = có case fail, `2` = lỗi setup
  (ví dụ không tìm thấy Godot binary).
- Log thô nằm ở `build/headless-regression/` (`import.log`, `run.log`,
  `summary.txt`; thư mục `build/` đã được gitignore).

Case hiện tại kiểm tra: project import sạch, main scene load headless với
marker `[SYSTEM_READY]`, ba nhân vật Fire Knight / Wind Hashashin /
Ground Monk có mặt trong roster với idle preview frames đã load
(`[FRAMES_LOADED] <id> idle=<n>`, `n > 0`), hai module self-test pass —
hitstop (`[HITSTOP_SELFTEST] PASS`: trigger lengths theo attack weight,
resume, off/intensity controls) và camera shake
(`[CAMERA_SHAKE_SELFTEST] PASS`: trigger trauma/non-zero offset, decay về
zero, toggle/intensity 0 off, clean reset) — và không có
`SCRIPT ERROR` / parse error / failed resource load trong log chạy.

## Thêm case

Sửa `tests/headless/cases.json` (không cần sửa runner):

- `required_patterns`: marker regex bắt buộc xuất hiện trong log chạy.
- `forbidden_patterns`: regex không được xuất hiện trong log chạy.
- Mỗi case gồm `id` (duy nhất, snake_case), `description`, `pattern`
  (regex Python; nhớ escape `[` thành `\\[` trong JSON).
- `quit_after_frames`: số frame chạy trước khi thoát (mặc định 10).

Khi thêm nhân vật mới vào roster, thêm một `required_patterns` tương ứng
với marker `[FRAMES_LOADED]` của nhân vật đó trong cùng PR.
