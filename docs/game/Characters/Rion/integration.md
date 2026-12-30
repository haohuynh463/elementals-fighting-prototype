# Rion — Tích hợp pack v2.5 & checklist QA

**Trạng thái:** Đang tích hợp trên branch `lead/rion-integration-v2`
(30/12/2026) từ RION_RED_CORE_2D pack v2.5 (identity A=18/B=46/C=12, pixel trắng biên 185, 6/6 suite PASS_WITH_WARNINGS). Hào đã xác nhận chạy/build code repo
Elementals để tích hợp Rion và build APK. Chưa merge `main`, chưa QA
exact-head, số cân bằng là draft ([balance.md](balance.md)), asset
AI-generated chưa kiểm chứng thương mại
([assets-license.md](assets-license.md)).
`docs_sync: updated` (PR tích hợp ghi dòng này).

## Phạm vi tích hợp v2

- Rion là nhân vật chọn được thứ 4 bên cạnh Fire Knight / Wind Hashashin /
  Ground Monk; CPU điều khiển nhân vật kế tiếp trong danh sách (chọn nhân
  vật đứng trước Rion để CPU là Rion, chọn Rion để đấu nhân vật kế tiếp).
- Điều khiển: J combo 4 (jab phải → jab trái → cross phải → laser trái tê
  liệt 0,25s), K Chiêu 1 hover bật/tắt, L Chiêu 2 khiên giáp ảo, U Chiêu 3
  phá trần Quá Tải / tái kích hoạt >100% bắn chùm lõi ngực; Quá Nhiệt
  tối thiểu 5s khi kết thúc ở ≥100% hoặc chạm 100% ở trạng thái thường.
- Animation: [animation.md](animation.md) — pack v2.5 dùng thật
  `skill2_disappear` khi khiên hết (tự tan sau 8s draft kể cả HP đầy/
  Quá Tải 0%, giáp ảo chuyển hóa hết, hoặc vỡ khi hấp thụ trọn đòn); cast
  lại cộng dồn giáp ảo + làm mới thời lượng. `skill3_ultimate_beam` đủ thân 10/10 frame.
- Version bản Rion: Android + Android x86_64 cùng
  `version/code=4`, `version/name="0.2.5-rion"` trong `export_presets.cfg`
  (bản trước 0.1.0/code 1).

## Kiểm chứng CI (`.github/workflows/android-ci.yml`)

- Headless: `[SYSTEM_READY]`, `[FRAMES_LOADED] rion idle>=1`,
  `[RION_SELFTEST] PASS` (marker do code gameplay in; thiếu là CI FAIL).
- Export APK arm64-v8a + x86_64, apksigner verify, aapt badging kiểm
  `native-code` từng ABI và `versionCode='4' versionName='0.2.5-rion'`.
- Emulator x86_64: cài/chạy 1 lần (không retry che crash), screenshot màn
  chọn nhân vật (4 card) giữ nguyên như bằng chứng, logcat kiểm
  `[SYSTEM_READY]` + vòng lặp `[FRAMES_LOADED] <char> idle>=1` cho
  `fire_knight wind_hashashin ground_monk rion`, không crash/ANR.
  Không thêm arg screenshot riêng cho Rion trong emulator để tránh flaky;
  chụp Rion trong trận thuộc QA thủ công/video khi cần.

## Checklist QA (exact-head, trước merge/gửi APK)

### Chọn nhân vật & trận đấu cơ bản
- [ ] Màn chọn hiện 4 card (Fire Knight, Wind Hashashin, Ground Monk,
      Rion), preview idle Rion có frame thật, không card trống/lệch.
- [ ] Chọn Rion bằng phím (A/D hoặc ←/→ + Enter/J) và bằng chuột/cảm ứng;
      vào trận đúng nhân vật, CPU là nhân vật kế tiếp.
- [ ] Rion di chuyển/nhảy/đỡ/lăn, quay mặt trái/phải (`flip_h`) đúng,
      chân bám đất, không lơ lửng/lắc lư ngoài hover.

### Combo & kỹ năng Rion
- [ ] J nối đủ combo 4: jab phải → jab trái → cross phải đẩy lùi thoáng
      chốc → laser trái xuyên thấu + tê liệt 0,25s; đánh hụt không kẹt state.
- [ ] K bật/tắt hover: lơ lửng sát đất (không bay), Quá Tải tăng khi hover,
      đòn cận chiến lướt áp sát, laser đòn 4 không áp sát; chạm 100% ở
      trạng thái thường → Quá Nhiệt 5s không hành động.
- [ ] L khiên: xung đẩy kẻ địch gần, giáp ảo hiện/tiêu hao đúng, tốc đánh
      tăng khi khiên còn, hồi chiêu giảm 0,25s/đòn trúng, cast lại cộng dồn
      không vượt cap draft + làm mới thời lượng; HP đầy/Quá Tải 0% khiên
      vẫn tự tan sau 8s draft, xóa giáp ảo/tăng tốc đánh.
- [ ] U Chiêu 3: phá trần >100%, combo đổi 2 Cross phản lực, rút HP từ
      100% (có thể tự chết khi đang bật), tắt ở ≤100% không bắn beam.
- [ ] U tái kích hoạt khi >100%: bắn chùm lõi ngực xuyên địch, kết thúc
      Chiêu 3, vào Quá Nhiệt ≥5s tới khi Quá Tải <100%; dãy frame beam
      đủ thân nhân vật 10/10 frame.
- [ ] Sau khi tắt Chiêu 3, rút HP không đưa HP xuống dưới 1.
- [ ] HUD thanh Quá Tải/VFX tier 0–25/25–50/50–75/75–99% tăng dần, 0% tắt
      hẳn, không vòng dưới chân, không che mặt/hitbox.

### CPU Rion
- [ ] Chọn nhân vật đứng trước Rion để CPU là Rion: CPU tiến/đánh, dùng
      hover/khiên/Chiêu 3 hợp lý theo khoảng cách + Quá Tải, không đứng
      yên/kẹt state/Quá Nhiệt vô hạn.

### Regression 3 nhân vật cũ
- [ ] Fire Knight, Wind Hashashin, Ground Monk: chọn được, preview idle có
      frame, J/K/L/U + air attack + tuyệt chiêu 50 nộ hoạt động như trước.
- [ ] Vòng CPU kế tiếp đúng với 4 nhân vật; R đấu lại giữ nhân vật, Esc/C
      về màn chọn, đếm giờ 99, thắng/thua không regression.

### APK & CI
- [ ] CI Android xanh trên exact head: headless marker Rion + selftest PASS,
      export 2 APK, apksigner/aapt đạt, emulator screenshot + logcat 4 nhân
      vật idle>=1, không crash/ANR.
- [ ] APK arm64-v8a và x86_64 cùng versionCode 4 / versionName
      `0.2.5-rion`, ghi SHA-256 + commit/branch khi gửi Hào.
- [ ] Cài đè lên bản 0.1.0 (code 1) / 0.2.0-rion (code 2) không lỗi hạ version (code 3 lớn hơn).

## Rủi ro / việc còn mở

- `[RION_SELFTEST] PASS` phụ thuộc code gameplay in marker trong headless
  run 10 frame (`--quit-after 10`): nếu selftest chạy muộn hơn cửa sổ này
  hoặc chỉ chạy khi vào trận, CI sẽ FAIL dù game đúng — cần gameplay xác
  nhận marker in ngay lúc khởi động.
- Balance/hitbox vẫn là draft, chưa playtest tune; chờ Hào chơi thử và
  duyệt visual trong game.
- Số cân bằng/hitbox/frame data draft, chưa playtest; AI-generated chưa
  kiểm chứng thương mại (xem assets-license.md).


## Checkpoint 30/12/2026 (asset v2)

Asset v2 `RION_RED_CORE_2D` đã thay vào scaffold qua
`tools/import_rion_assets.py` (27 animation/197 frame, 12 VFX/82 frame,
13 SFX, UI/icon); asset v1 đã loại khỏi đường giao, `skill2_disappear`
không import. Tiếp theo: Godot headless/self-test, commit branch
`lead/rion-integration-v2`, PR + CI android-ci/emulator, build APK arm64
gửi Hào; không merge `main` khi chưa QA exact-head.

## QA emulator gameplay (30/12/2026)

- Android CI emulator không chỉ mở game/chụp màn chọn nhân vật:
  `tools/qa_emulator_test.py` lái APK x86_64 bằng adb tap nút cảm ứng và
  kiểm chứng từ marker logcat `[QA_EVENT]` (chuyển state thật),
  `[QA_HIT]`, `[QA_SFX]`, `[QA_SNAPSHOT]` (FPS/Quá Tải mỗi 2 giây).
- Case: chọn Rion/vào trận, di chuyển/nhảy, combo 4 đúng thứ tự, Chiêu 1
  hover bật/di chuyển/tắt, Chiêu 2 khiên + `skill2_disappear`, Chiêu 3
  transform/cross/beam, Quá Nhiệt + hồi phục, SFX, regression Fire
  Knight/Wind Hashashin/Ground Monk, CPU Rion hoạt động, crash/ANR,
  video + screenshot từng chiêu trong artifact CI.
- Preview Capture: harness `tools/preview_capture/capture_preview.py` đã
  thêm `rion` vào roster (combo 4, nội tại Quá Tải, VFX tags) và action
  `fight`; game nhận `--demo-fight-rion` để vào trận Rion không tự thoát
  như `--screenshot-fight-rion`. Trước đó run 52703354944/52704537930
  fail vì argparse từ chối `--character rion`/`--action fight`.
- Giới hạn: emulator đánh giá hình ảnh/timing/logic; không thay cảm giác
  chạm thật, game feel hay balance trên máy Hào. Audio emulator CI tắt
  (`-noaudio`) nên SFX chỉ kiểm chứng marker phát, chưa nghe thật.
