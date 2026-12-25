# Elementals Fighting Prototype

Bản chơi thử game đối kháng 2D bằng Godot 4.3: người chơi chọn **Fire Knight**, **Wind Hashashin**, **Ground Monk** hoặc **Red Metal** (prototype nội bộ, xem `ROSTER.md`/`CREDITS.md`), CPU điều khiển nhân vật kế tiếp trong danh sách (vòng tròn), hướng tới điện thoại và PC.

## Chạy source

Repo lưu 649 file PNG trong `assets.tar.gz.b64` (gồm Red Metal Phase 1: identity-rework pilot idle/guard 6 frame + attack1 12 frame từ một identity-lock sheet (visual-rework pilot bị REJECT vì idle/attack đọc thành hai nhân vật; chờ QA identity verdict + Hào duyệt trước khi redo attack2/attack3/skill) + attack2 12 frame + attack3 12 frame + Skill 1 Phản lực xung kích 12 frame + Skill 2 Tia năng lượng tay 12 frame vẽ tay mới chuyển động mượt nối tiếp nhau + 2 action còn lại mỗi action 4 keyframe vẽ tay mới = 68 frame; state Red Metal ngoài Phase 1 còn placeholder transform, xem `ROSTER.md`) vì kênh push hiện tại chỉ nhận file văn bản. Giải nén asset một lần:

```bash
python3 tools/unpack_assets.py
```

Sau đó mở `project.godot` bằng Godot 4.3+ và chạy scene chính. Godot sẽ tự tạo lại thư mục `.godot/` và các file `.import`.

## Điều khiển

Màn hình chọn nhân vật (hiển thị khi mở game):

- A/D hoặc ←/→: chuyển lựa chọn vòng tròn giữa Fire Knight, Wind Hashashin, Ground Monk và Red Metal
- Enter hoặc J: xác nhận và vào trận (CPU là nhân vật kế tiếp trong danh sách)
- Chuột/cảm ứng: chạm/click vào thẻ nhân vật để chọn và vào trận ngay

Trong trận:

- A/D hoặc ←/→: di chuyển
- W / Space: nhảy
- S / ↓: đỡ (giảm sát thương)
- Shift: lăn (miễn nhiễm trong lúc lăn)
- J: **ĐÁNH** — một nút đánh thường duy nhất, bấm lặp trong cửa sổ combo 0,95s để nối chuỗi (Fire Knight 3 đòn, Wind Hashashin 4 đòn, Ground Monk 3 đòn, Red Metal 3 đòn); hết cửa sổ, trúng đòn, lăn, nhảy hoặc dùng skill thì reset về đòn đầu. Trên không J là air attack.
- K: **Skill 1** riêng theo nhân vật (cooldown/nộ hiển thị trên HUD)
- L: **Skill 2** riêng theo nhân vật (cooldown/nộ hiển thị trên HUD)
- U: tuyệt chiêu riêng (cần 50 nộ)
- Nội tại: Fire Knight Dấu lửa (tích dấu/cháy/kích nổ combo 3), Wind Hashashin Nhịp gió (tốc chạy/hồi Skill 1, combo 4 chỉ xuyên sau lưng khi đòn trước trúng), Ground Monk Quán tính đá (giáp giảm sát thương/kháng ngắt/chuyển chấn động), Red Metal Nhiệt động cơ (đánh thường xả nhiệt, quá nhiệt xả khói gần). HUD hiện trạng thái nội tại.
- Red Metal: Skill 1 Jet Dash (lướt phản lực), Skill 2 Hand Beam (tia tay), tuyệt chiêu Chest Beam (tia ngực); skill/tuyệt chiêu tăng nhiệt 25/35/50, nhiệt tự nguội, quá nhiệt (≥100) khóa Skill 1/Skill 2/tuyệt chiêu 3s nhưng ĐÁNH vẫn dùng được. Đòn thường khởi động/hồi chiêu nặng, đứng yên khi nạp tia.
- F: bật/tắt rung màn hình khi trúng đòn (camera shake)
- G: bật/tắt hitstop (đóng băng ngắn 40–90 ms khi đòn trúng thật, đòn nặng đóng băng lâu hơn đòn nhẹ, đỡ đòn ngắn nhất; đánh hụt không đóng băng, HUD/nút cảm ứng/đồng hồ trận vẫn chạy)
- R: đấu lại (giữ nguyên nhân vật đã chọn)
- Esc hoặc C: về màn hình chọn nhân vật
- Điện thoại/web cảm ứng: nút ĐÁNH / SKILL 1 / SKILL 2 / TUYỆT CHIÊU trên màn hình (nút CHỌN NV để về màn hình chọn nhân vật)

## Tính năng MVP

Màn hình chọn nhân vật (preview idle, tên/mô tả ngắn, CPU là nhân vật kế tiếp), sân rừng phẳng, 4 nhân vật chọn được (2 nhân vật mỗi trận), AI máy đơn giản, di chuyển/nhảy/đỡ/roll, một nút ĐÁNH nối combo + Skill 1 + Skill 2 + tuyệt chiêu riêng + air attack, thanh máu/nộ, đếm giờ 99, thắng/thua, đấu lại, hiệu ứng trúng đòn/đỡ/tuyệt chiêu và camera shake nhẹ và hitstop ngắn khi đòn trúng (đỡ đòn rung rất nhẹ và đóng băng ngắn nhất, đánh hụt không rung/không đóng băng; HUD, nút cảm ứng và đồng hồ trận không bị đóng băng theo, bấm F để tắt/bật rung, G để tắt/bật hitstop).

## Export

Preset Web, Windows, Linux và Android nằm trong `export_presets.cfg`. Build không được commit vào repo.

### Export Android (debug APK)

Đã kiểm chứng export thành công ngày 2026-12-19 với Godot 4.3.stable, OpenJDK (Temurin) 17, Android SDK Platform-Tools 37.0.4, Build-Tools 34.0.0, Platform android-34 và CMake 3.10.2.4988404. APK debug thu được khoảng 24 MB, package `com.hao.elementalsfighting`, versionName `0.1.0`, minSdk 21, targetSdk 34.

Trạng thái hiện tại ở mức tổng quan: repo có hai workflow CI — **Android CI** (`.github/workflows/android-ci.yml`, build/kiểm tra Android và upload artifact) và **Headless Regression** (`.github/workflows/headless-regression.yml`, chạy Godot headless và upload artifact log). Android CI emulator/GitHub Actions đã qua QA và merge qua PR #18; PR #20 sửa preview/VFX bản export/Android đã merge vào `main`. Chi tiết artifact/checksum/release readiness cập nhật theo cổng Dev-Platform trong `docs/ROADMAP.md`, không hardcode SHA/checksum nhanh cũ vào README. Hào vẫn không phải tester bắt buộc: cài/chơi thử trên thiết bị thật chỉ khi rảnh hoặc muốn, không phải yêu cầu bắt buộc.

Các bước lặp lại trên máy mới (Linux; Windows/macOS tương tự với đường dẫn tương ứng):

1. Cài Godot 4.3 và export templates cùng phiên bản (Editor > Manage Export Templates, hoặc giải nén `Godot_v4.3-stable_export_templates.tpz` vào thư mục export templates của Godot).
2. Cài OpenJDK 17 và đặt `JAVA_HOME` trỏ tới thư mục JDK.
3. Cài Android SDK command-line tools, đặt `ANDROID_HOME` (và `ANDROID_SDK_ROOT`) trỏ tới thư mục SDK, rồi cài các gói:

   ```bash
   sdkmanager --sdk_root="$ANDROID_HOME" \
     "platform-tools" \
     "build-tools;34.0.0" \
     "platforms;android-34" \
     "cmdline-tools;latest" \
     "cmake;3.10.2.4988404" \
     "ndk;23.2.8568313"
   ```

   (NDK/CMake chỉ cần khi bật Gradle build; preset hiện tại dùng `gradle_build/use_gradle_build=false`.)
4. Tạo debug keystore chỉ trên máy build, ngoài repo, ví dụ `~/.android/debug.keystore`:

   ```bash
   keytool -genkeypair -v \
     -keystore ~/.android/debug.keystore \
     -storepass android -alias androiddebugkey -keypass android \
     -keyalg RSA -keysize 2048 -validity 10000 \
     -dname "CN=Android Debug,O=Android,C=US"
   ```

   Không commit keystore, mật khẩu hay secret thật vào repo.
5. Trong Godot, mở Editor Settings và đặt:
   - `export/android/java_sdk_path`: thư mục JDK 17
   - `export/android/android_sdk_path`: thư mục Android SDK
   - `export/android/debug_keystore`: đường dẫn debug keystore ở bước 4, kèm user `androiddebugkey` và mật khẩu tương ứng
6. Giải nén asset, import project rồi export bằng preset `Android`:

   ```bash
   python3 tools/unpack_assets.py
   godot --headless --path . --import
   mkdir -p ../build/android
   godot --headless --path . --export-debug "Android" ../build/android/ElementalsFighting.apk
   ```

   Lưu ý: `project.godot` phải bật `textures/vram_compression/import_etc2_astc=true` trong mục `[rendering]`; thiếu dòng này Godot 4.3 sẽ báo lỗi cấu hình chung chung "Cannot export project with preset \"Android\" due to configuration errors" mà không nêu rõ nguyên nhân.
7. Kiểm tra APK; cài lên thiết bị thật là bước tùy chọn khi muốn chơi thử:

   ```bash
   "$ANDROID_HOME/build-tools/34.0.0/apksigner" verify --verbose ../build/android/ElementalsFighting.apk
   "$ANDROID_HOME/platform-tools/adb" install -r ../build/android/ElementalsFighting.apk
   ```

Không commit APK/AAB hay thư mục build vào repo.

## Asset và cộng tác

Ưu tiên asset miễn phí có sẵn trên mạng, tôn trọng license/credit; không tự vẽ khi đã có bản phù hợp. Nguồn và license ở `CREDITS.md`, nhân vật mở rộng ở `ROSTER.md`.

## Bản đồ tài liệu

- Kế hoạch triển khai theo cổng: [`docs/ROADMAP.md`](docs/ROADMAP.md)
- Luật làm việc của đội: [`AGENTS.md`](AGENTS.md), [`CONTRIBUTING.md`](CONTRIBUTING.md)
- Idle guard/next-queue (luật canonical): mục "Idle guard / next-queue" trong [`AGENTS.md`](AGENTS.md); contract helper: [`tools/agent_bell/README.md`](tools/agent_bell/README.md)
- Queue producer (`tools/lead_automation/queue_producer.py`): item approved-queue trùng `event_id`/`work_key` với dòng STATUS của cùng role ở state terminal (`done`/`idle`/`completed`/`closed`) bị suppress `already_terminal_same_work`, không phát lại việc đã DONE; việc mới khác event/work-key vẫn ready. Kiểm: `python3 -m unittest tools.lead_automation.test_idle_guard` và `python3 tools/lead_automation/queue_producer.py --benchmark`.
- Watchdog ack_rearmed/trace-ingest (`tools/lead_automation/watchdog.py`): amendment cùng `event_id` đã CLAIM/checkpoint/DONE không re-arm ACK (`ack_rearm_suppressed_already_progress`); trace CLAIM/heartbeat/DONE được ingest trước khi kết luận quá hạn (trace trong hạn không báo giả pickup-late, trace ngoài hạn/thiếu vẫn alert sau hai poll, ingest trùng idempotent, heartbeat rỗng không gia hạn, sai role/event/timestamp malformed/tương lai phân loại fail-safe). Kiểm: `python3 -m unittest tools.lead_automation.test_watchdog` và `python3 tools/lead_automation/watchdog.py --benchmark`.
- Trạng thái hiện tại/hàng đợi: STATUS Issue #15 trên GitHub
- Cân bằng và hướng AI: [`docs/BALANCE.md`](docs/BALANCE.md)
- Nguồn/license asset: [`CREDITS.md`](CREDITS.md); danh sách nhân vật: [`ROSTER.md`](ROSTER.md)
- `orchestrator/` là legacy/archive, không dùng làm chỉ thị vận hành hiện tại.
