# Elementals Fighting Prototype

Bản chơi thử game đối kháng 2D bằng Godot 4.3: người chơi chọn **Fire Knight**, **Wind Hashashin**, **Ground Monk** hoặc **Rion "Lõi Đỏ"** (prototype v2, bản 0.2.0-rion; combo 4 đòn, Chiêu 1 lơ lửng, Chiêu 2 khiên tự sửa chữa, Chiêu 3 phá giới hạn Quá Tải — chi tiết `docs/game/Characters/Rion/`), CPU điều khiển nhân vật kế tiếp trong danh sách, hướng tới điện thoại và PC.

## Chạy source

Repo lưu 535 file PNG trong `assets.tar.gz.b64` vì kênh push hiện tại chỉ nhận file văn bản. Giải nén asset một lần:

```bash
python3 tools/unpack_assets.py
```

Sau đó mở `project.godot` bằng Godot 4.3+ và chạy scene chính. Godot sẽ tự tạo lại thư mục `.godot/` và các file `.import`.

## Điều khiển

Màn hình chọn nhân vật (hiển thị khi mở game):

- A/D hoặc ←/→: chuyển lựa chọn giữa Fire Knight, Wind Hashashin, Ground Monk và Rion
- Enter hoặc J: xác nhận và vào trận (CPU là nhân vật kế tiếp trong danh sách)
- Chuột/cảm ứng: chạm/click vào thẻ nhân vật để chọn và vào trận ngay

Trong trận:

- A/D hoặc ←/→: di chuyển
- W / Space: nhảy
- S / ↓: đỡ (giảm sát thương)
- Shift: lăn (miễn nhiễm trong lúc lăn)
- J: ĐÁNH • K: SKILL 1 • L: SKILL 2
- U: TUYỆT CHIÊU (cần 50 nộ; chưa đủ nộ bấm sẽ không kích hoạt và không trừ nộ)
- F: bật/tắt rung màn hình khi trúng đòn (camera shake)
- G: bật/tắt hitstop (đóng băng ngắn 40–90 ms khi đòn trúng thật, đòn nặng đóng băng lâu hơn đòn nhẹ, đỡ đòn ngắn nhất; đánh hụt không đóng băng, HUD/nút cảm ứng/đồng hồ trận vẫn chạy)
- R: đấu lại (giữ nguyên nhân vật đã chọn)
- Esc hoặc C: về màn hình chọn nhân vật
- Điện thoại/web cảm ứng: nút ĐÁNH/SKILL 1/SKILL 2/TUYỆT CHIÊU ở góc dưới phải (TUYỆT CHIÊU tách riêng phía trên, hiện nộ hiện tại/50 hoặc SẴN SÀNG), nút di chuyển/nhảy/đỡ/lăn ở góc dưới trái, nút CHỌN NV để về màn hình chọn nhân vật. HUD hiện nhãn nội tại hai phía và mốc ▼50 trên thanh nộ; trạng thái cooldown/nhiệt/Arc Charge hiện khi gameplay cung cấp các field đó (xem `docs/HUD_TOUCH_POLISH.md`)

## Tính năng MVP

Màn hình chọn nhân vật (preview idle, tên/mô tả ngắn, CPU là nhân vật kế tiếp), sân rừng phẳng, 4 nhân vật chọn được (2 nhân vật mỗi trận), AI máy đơn giản, di chuyển/nhảy/đỡ/roll, ĐÁNH/SKILL 1/SKILL 2 + air attack + TUYỆT CHIÊU, thanh máu/nộ, đếm giờ 99, thắng/thua, đấu lại, hiệu ứng trúng đòn/đỡ/tuyệt chiêu và camera shake nhẹ và hitstop ngắn khi đòn trúng (đỡ đòn rung rất nhẹ và đóng băng ngắn nhất, đánh hụt không rung/không đóng băng; HUD, nút cảm ứng và đồng hồ trận không bị đóng băng theo, bấm F để tắt/bật rung, G để tắt/bật hitstop).

## Export

Preset Web, Windows, Linux và Android nằm trong `export_presets.cfg`. Build không được commit vào repo.

### Export Android (debug APK)

Đã kiểm chứng export thành công ngày 2026-12-19 với Godot 4.3.stable, OpenJDK (Temurin) 17, Android SDK Platform-Tools 37.0.4, Build-Tools 34.0.0, Platform android-34 và CMake 3.10.2.4988404. APK debug thu được khoảng 24 MB, package `com.hao.elementalsfighting`, versionName `0.1.0`, minSdk 21, targetSdk 34.

Trạng thái hiện tại ở mức tổng quan: repo có hai workflow CI — **Android CI** (`.github/workflows/android-ci.yml`, build/kiểm tra Android và upload artifact) và **Headless Regression** (`.github/workflows/headless-regression.yml`, chạy Godot headless và upload artifact log). Android CI emulator/GitHub Actions đã qua QA và merge qua PR #18; PR #20 sửa preview/VFX bản export/Android đã merge vào `main`. Chi tiết artifact/checksum/release readiness cập nhật theo cổng Dev-Platform trong `docs/ROADMAP.md`, không hardcode SHA/checksum nhanh cũ vào README. Hào vẫn không phải tester bắt buộc: cài/chơi thử trên thiết bị thật chỉ khi rảnh hoặc muốn, không phải yêu cầu bắt buộc. Android CI còn chạy QA gameplay trên emulator thật (`tools/qa_emulator_test.py`): adb chạm nút cảm ứng chọn Rion/vào trận, di chuyển/nhảy, combo 4, Chiêu 1 hover, Chiêu 2 khiên+tan, Chiêu 3+beam, Quá Nhiệt, regression 3 nhân vật cũ và CPU Rion; kết quả từng case đối chiếu marker `[QA_EVENT]`/`[QA_HIT]`/`[QA_SFX]`/`[QA_SNAPSHOT]` trong logcat, kèm video/screenshot/gfxinfo trong artifact. Emulator không thay cảm giác chạm/game feel/balance trên máy thật.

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
- Incident completeness/prevention gate (`tools/lead_automation/incident_gate.py`, Issue #141): record incident/decision thiếu owner, đoạn lỗi, root-cause (hoặc unknown + measurement plan/deadline), điểm ép cụ thể, fault-injection, deadline, evidence, QA/merge/sync gate hoặc stale warning bị CI `incident-gate` từ chối; đóng/tuyên bố fixed cần `qa_verdict: pass` + merge/sync evidence; enforcement prompt-only/advisory bị từ chối. Chi tiết: [`docs/INCIDENT_GATE.md`](docs/INCIDENT_GATE.md). Kiểm: `python3 -m unittest tools.lead_automation.test_incident_gate` và `python3 tools/lead_automation/incident_gate.py --dry-run`.
- Trạng thái hiện tại/hàng đợi: STATUS Issue #15 trên GitHub
- Cân bằng và hướng AI: [`docs/BALANCE.md`](docs/BALANCE.md)
- Metadata/event/hitbox animation (canvas 256x256, pivot cố định (128,240), chỉ vẽ phải + `flip_h`, hitbox/hurtbox/projectile/VFX tách sprite): [`tools/animation_metadata/README.md`](tools/animation_metadata/README.md). Phía Godot đọc/validate cùng contract bằng loader fail-closed `scripts/animation/animation_metadata_loader.gd` (parity với validator Python, metadata sai bị từ chối kèm lỗi rõ, không tự sửa). Kiểm: `python3 tools/animation_metadata/validate_animation_metadata.py tools/animation_metadata/fixtures/red_metal_idle.json tools/animation_metadata/fixtures/red_metal_attack01.json`, `python3 -m unittest discover -s tools/animation_metadata -v` và `godot --headless --path . --script tools/animation_metadata/godot_loader_test.gd`.
- Nguồn/license asset: [`CREDITS.md`](CREDITS.md); danh sách nhân vật: [`ROSTER.md`](ROSTER.md)
- `orchestrator/` là legacy/archive, không dùng làm chỉ thị vận hành hiện tại.

- Emergency Sentinel watchdog killed-child restart (Issue #315 cycle 4): [`docs/agents/emergency-sentinel.md`](docs/agents/emergency-sentinel.md) — `tools/agents/emergency_sentinel/watchdog.py` tự restart child bị SIGKILL (`rc<0`) với backoff 5s nhân đôi cap 60s (run khỏe >=300s reset), ghi `restart.jsonl` (`reason: child_killed`, `gap_seconds`/`backoff_s`/streak/old+new PID), crash-loop >=5 killed exits/600s fail-closed BLOCKED_SYSTEM exit 5; liveness ledger `tools/agents/sentinel_liveness/ledger.py` `required_backoff_seconds` cùng ladder 5,10,20,40,60 cap 60s (không còn cap 300s kéo gap quá contract), boot-change 0s, healthy-run reset 5s. `tools/agents/emergency_sentinel/manifest.json` giữ sha256/bytes exact cho watchdog/test/docs/ledger. Kiểm: `python3 tools/agents/emergency_sentinel/test_watchdog.py` (gồm fault-injection child SIGKILL x3, crash-loop BLOCKED, ledger-on kill restart gap/backoff + cap60) và `python3 tools/agents/sentinel_liveness/test_ledger.py`.
- Reconcile loop event-as-bell (Issue #259): [`docs/agents/reconcile-loop.md`](docs/agents/reconcile-loop.md) — pure controller `tools/lead_automation/reconcile_loop.py` + production caller `tools/lead_automation/reconcile_caller.py` + fetcher/executor adapter `tools/lead_automation/reconcile_adapter.py` (fetch tươi STATUS #15/comments #259/registry/PR-CI qua Composio MCP, `None`/thiếu field/fetch vắng mặt fail-closed `fetch_blocked`, chặn stale STATUS seq + future-timestamp clock skew, ledger atomic persist sau mỗi action, malformed PR/registry/comment fail-closed + executor chỉ persist khi response có comment id kiểm chứng được, executor comment canonical marker-dedupe + bell, CLI emit-only/`--confirm-executed`/`--execute`), webhook/Sentinel/hook/cron chỉ là chuông đánh thức một reconcile pass từ GitHub state tươi, action idempotent theo stable key + ledger. Kiểm: `python3 tools/lead_automation/test_reconcile_loop.py` (39 fault-injection tests) + `python3 tools/lead_automation/test_reconcile_caller.py` (16 tests) + `python3 tools/lead_automation/test_reconcile_adapter.py` (9 tests). Gắn vào vòng watchdog đang chạy chờ QA verdict exact-head + Lead bật runtime; chưa production-closed.
