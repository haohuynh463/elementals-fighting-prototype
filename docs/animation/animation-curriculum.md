# Animation Curriculum — cổng học bắt buộc trước pilot animation

- Version: `1.1.1`
- Registry máy đọc được: `docs/animation/animation-curriculum-gate.json`
- Validator: `tools/animation/animation_curriculum_gate.py`
- Vai bắt buộc qua cổng: `Character/Content`
- Event áp dụng đầu tiên: `content-red-metal-anatomy-pixel-idle-20261225-2200` (Issue #141, PR #200)

## 0. Quy tắc cổng (đọc trước mọi chương)

Tài liệu này chỉ gọi là **lưu bền (canonical)** sau khi PR chứa nó được QA PASS
exact-head và Lead merge vào `main` có SHA. Trước merge, đây là bản nháp trong PR:
không tuyên bố đã lưu bền, không tính Character/Content đã đọc bản canonical,
không vẽ frame pilot, không làm bản thiết kế/splash chính thức.

Sau merge `main`, Character/Content phải:

1. Đọc toàn bộ tài liệu này **từ Git `main`** (không dùng bản nháp/local/trí nhớ),
   kiểm `doc_version` + `doc_sha256` khớp registry.
2. Làm bài tập + bài kiểm tra của cả 12 chương, nộp manifest
   `assets/red_metal/pilot_pixel_idle/curriculum/gate-manifest.json` trên PR #200
   gồm read receipt từng chương, `path` + `sha256` bài tập/bài kiểm tra,
   `qa_verdict` từng chương và `qa_overall`.
3. QA chấm độc lập từng chương (PASS/FAIL riêng 12 chương + overall, exact-head).
   Tự khai đã học không tính. Một chương FAIL là overall FAIL: sửa và nộp lại
   chương đó, cấm vẽ pilot.
4. Chạy validator, chỉ khi **exit 0 + QA overall PASS** mới mở phase vẽ pilot
   (Red Metal idle 8 frame pixel/onion-skin). Validator exit khác 0, QA FAIL,
   thiếu bằng chứng: sửa gate/bài làm, cấm bắt đầu pilot, không merge PR #200,
   không đưa vào game trước QA visual PASS exact-head + Hào duyệt.

Lệnh validator mẫu (từ gốc repo, sau khi có manifest):

```bash
python3 tools/animation/animation_curriculum_gate.py \
  --registry docs/animation/animation-curriculum-gate.json \
  --manifest assets/red_metal/pilot_pixel_idle/curriculum/gate-manifest.json \
  --doc docs/animation/animation-curriculum.md \
  --exact-head <exact-head-của-PR-chứa-manifest>
```

### Identity-lock Red Metal (áp dụng xuyên suốt mọi bài tập)

Mẫu gốc Hào gửi (Lead stage: branch `lead/mech-avatar-source-20261224`,
commit `9ab84f9af8a56f5c67ff7fd00ae7718255e45b0f`,
path `assets/red_metal/reference/red-metal-original-3294.jpg.b64`,
SHA-256 file gốc `5a2611099b644303719db523443a0aec656e173f5241a80c9dcd376417b0c007`):
cao thon, đầu nhỏ, tay/chân dài, mặt nạ vàng dài, mắt xanh, giáp đỏ sẫm,
mảng vàng lớn ở ngực trên/bắp tay/cẳng tay/gối, lõi ngực kim cương xanh trong
mảng vàng, mạch xanh mảnh, đèn xanh lòng bàn tay. Mọi bài tập dùng tỉ lệ này;
vẽ đậm người/chân ngắn/đầu to là FAIL identity dù pose đúng. Khi tải reference
phải kiểm magic bytes/SHA và ghi rõ cách đọc, không đoán định dạng.

### Cấm tuyệt đối trong pilot sau cổng

AI sprite sheet rời; transform/tween/warp/morph; kéo/dãn/thu-phóng/lật/xoay
frame cũ thành frame mới; dịch root khi chân đứng yên; ghi đè Attack01 C2–C6
hiện tại; sửa gameplay/HUD trong PR pilot; tự merge; tự verdict PR của mình.

## Relearning gate — quy tắc lâu dài khi quên/sai kiến thức đã học

Mỗi lần Character/Content làm animation có dấu hiệu quên/sai kiến thức đã học —
giải phẫu/tỉ lệ/khớp, pose/silhouette, trọng tâm/quán tính,
timing/spacing/anticipation/impact/recovery, phối cảnh/khối xoay, chuyển động
phụ, pixel clusters/palette/ánh sáng/viền, đọc reference, onion-skin/tự kiểm
quay chậm, identity/root/baseline — thì bắt buộc:

1. **Dừng action đang làm ngay**, không nộp DONE/preview như bản đạt, không vẽ
   tiếp để lách.
2. **Ghi incident truy lại được**: `incident_id`, `detected_at`, `event_id`,
   `pr`, `frame_or_action`, `chapter_id`, `evidence_paths`,
   `owner=Character/Content`, `qa_owner=QA`, `deadline` học lại + kiểm tra lại,
   `gate_state=locked`.
3. Character/Content **đọc lại đúng chương liên quan từ Git `main`**, kiểm
   version/checksum, làm lại bài tập + bài kiểm tra của chương đó, nộp
   `read_receipt` + `retest_path`/`retest_sha256`.
4. QA độc lập kiểm tra lại chương đó exact-head; chỉ QA PASS mới
   `gate_state=unlocked` và tiếp tục action. QA FAIL thì học/sửa/nộp lại,
   action vẫn dừng. Tự khai đã học lại không tính.

Registry `animation-curriculum-gate.json` chứa schema `relearning_incidents[]`
với các trường trên cộng `qa_verdict{comment_id,exact_head,result}`.
Validator exit khác 0 khi có incident `gate_state=locked`, thiếu read
receipt/bài kiểm tra lại, QA verdict thiếu/FAIL/exact-head lệch; chỉ exit 0 khi
mọi incident `unlocked` bằng QA PASS. Manifest trên PR pilot có thể nộp bản
incident cùng `incident_id` đã đủ bằng chứng QA PASS để mở khóa cho validator;
registry trên `main` được cập nhật ở PR tài liệu kế tiếp để lưu bền. Trước khi
validator/QA gate/incident chạy thật trên `main`, quy tắc này là **advisory +
incident còn mở**, không tuyên bố đã sửa gốc. Correction/sửa frame không đóng
incident học lại và không đảo process FAIL/pilot FAIL.

Áp dụng ngay: lỗi 3 tay, tay thủ ngang ngực, identity đậm người, root/chân
trước đây là trigger chương `anatomy-proportions-joints`,
`pose-silhouette-line-of-action`, `pixel-clusters-palette-light-outline`,
`onion-skin-self-review`; Character/Content phải qua curriculum 12 chương + QA
từng chương trước frame idle đầu tiên. Incident hạt giống nằm trong registry.

---

## Chương 1. `anatomy-proportions-joints` — Giải phẫu, tỉ lệ, khớp

- **Mục tiêu:** dựng skeleton đúng 2 tay/2 chân, tỉ lệ cao thon Red Metal, khớp
  không gãy ngược, tay thủ/tay đấm/chân trụ đúng cơ học.
- **Nội dung:** tỉ lệ đầu–thân–tay–chân (đầu nhỏ, tay/chân dài; cổ tay ngang
  hông khi buông, đầu ngón tay tới giữa đùi, khuỷu ngang eo); chuỗi
  vai–khuỷu–cổ tay–nắm và hông–gối–cổ chân–bàn chân, mỗi đoạn nối liên tục,
  không đoạn thừa; tay thủ: nắm gần cằm, cẳng tay dựng dọc trước ngực, khuỷu
  sát sườn (cấm cẳng tay nằm ngang xuyên ngực); tay đấm duỗi thẳng theo trục
  vai, nắm ngang vai/đầu; chân trụ bám đất phẳng, chân sau pivot mũi/gót bám
  baseline, cấm ba lê/kéo lê; trục hông và trục vai xoay ngược pha khi đấm.
- **Bài tập:** overlay skeleton 6 pose (idle, guard, windup, cross_peak,
  retract, thruster_landing) trên canvas khóa root/baseline, đánh dấu
  root/baseline/trọng tâm/trục hông/trục vai.
- **Bài kiểm tra:** bảng đếm từng pose: 2 vai/2 khuỷu/2 cổ tay/2 nắm +
  2 hông/2 gối/2 cổ chân/2 bàn chân, kèm tọa độ khớp.
- **PASS:** đủ 6 pose, đếm khớp đúng, tay thủ dọc gần cằm, tay đấm theo trục
  vai, chân bám baseline, tỉ lệ cao thon. **FAIL:** pose đọc thành 3 tay, tay
  thủ ngang ngực, cúi gập, chân sau rời đất kiểu ba lê, đậm người/chân ngắn.
- **Lỗi mẫu:** đoạn vàng buông dưới giáp vai sau đọc thành tay thứ ba (PR #200
  head `5423ced`, đã sửa ở `9478569`); cẳng tay thủ nằm ngang xuyên ngực.
- **Nguồn:** Andrew Loomis, *Figure Drawing for All It's Worth* (tỉ lệ/dựng
  hình); tóm tắt tỉ lệ truy lại được:
  https://www.numberanalytics.com/blog/the-art-of-drawing-the-human-figure
  (kiểm tra 2026-12-25). S. Michael Hampton, *Figure Drawing: Design and
  Invention* (gesture/khối).

## Chương 2. `pose-silhouette-line-of-action` — Pose, silhouette, đường hành động

- **Mục tiêu:** pose đọc rõ ở thumbnail/silhouette đen, một ý hành động mỗi pose.
- **Nội dung:** line of action (C-curve/S-curve qua đầu–thân–chân trụ);
  silhouette: khoảng âm (negative space) giữa tay–thân, chân–chân; staging một
  ý; tránh đoạn tay thừa/3 tay bằng cách tách chuỗi tay khỏi mảng giáp/màu;
  phóng đại có kiểm soát, không bẻ khớp.
- **Bài tập:** 6 pose chương 1 tô đen silhouette, thu nhỏ 25%, ghi động từ của
  từng pose.
- **Bài kiểm tra:** người chấm chỉ nhìn silhouette phải gọi đúng hành động;
  đếm tay/chân trên silhouette vẫn đúng 2/2.
- **PASS:** silhouette đọc đúng, khoảng âm rõ, line of action một đường.
  **FAIL:** silhouette thành cục, tay dính thân không khoảng âm, đọc 3 tay.
- **Lỗi mẫu:** hai tay chồng mảng vàng ngực thành một khối, nắm thủ biến mất.
- **Nguồn:** Frank Thomas & Ollie Johnston, *The Illusion of Life* (1981),
  nguyên tắc staging; tổng quan truy lại được:
  https://www.lafilm.edu/blog/history-and-use-12-principles-of-animation/
  (kiểm tra 2026-12-25). Line of action:
  https://3dposer.com/blog/line-of-action-guide/ (kiểm tra 2026-12-25).

## Chương 3. `weight-center-inertia` — Trọng lượng, trọng tâm, quán tính

- **Mục tiêu:** nhân vật có khối lượng: trọng tâm/đường trọng lực hợp lý,
  chuyển trọng lượng rõ, tiếp đất không trôi.
- **Nội dung:** trọng tâm trong đa giác đế khi đứng, ra ngoài đế có chủ đích
  khi lao/đấm kèm chân brace; đường trọng lực từ trọng tâm xuống baseline;
  quán tính: phần nặng khởi động/dừng chậm hơn phần nhẹ; weight shift
  hông–vai; root không dịch khi chân đứng yên; tiếp đất nén (recoil) rồi hồi.
- **Bài tập:** đánh dấu trọng tâm + đường trọng lực trên 6 pose chương 1, ghi
  chân chịu lực chính từng pose.
- **Bài kiểm tra:** bảng trọng tâm x so với đế chân từng pose + nhận xét cân
  bằng/brace.
- **PASS:** trọng tâm/đế hợp lý, chuyển trọng lượng đọc được, root/baseline
  khóa. **FAIL:** trọng tâm ngoài đế không brace, root trượt khi chân yên,
  nhân vật nhẹ như giấy.
- **Lỗi mẫu:** đấm cross mà hông không chuyển, hai chân cùng nhẹ, thân trôi.
- **Nguồn:** Richard Williams, *The Animator's Survival Kit* (weight shift,
  walks); bản ghi truy lại được: https://books.google.com/books?id=w1ADDQAAQBAJ
  (kiểm tra 2026-12-25).

## Chương 4. `timing-spacing` — Timing, spacing, easing

- **Mục tiêu:** phân biệt timing (số frame) với spacing (khoảng cách giữa các
  vị trí), nhịp 12 FPS cho game.
- **Nội dung:** slow-in/slow-out (spacing dày ở hai đầu, thưa ở giữa khi tăng
  tốc); frame hold giữ pose đọc; spacing đều = máy móc; arc của nắm/chân;
  chart timing ghi frame nào key/breakdown/inbetween; idle 8 frame ở 12 FPS là
  chu kỳ ~0.67s, chuyển động thở nhỏ, spacing nhỏ và đều có easing.
- **Bài tập:** timing chart cho idle 8 frame + một cú cross 7 frame, ghi spacing
  nắm tay từng frame.
- **Bài kiểm tra:** bảng frame/duration/spacing, chỉ ra slow-in/slow-out/hold.
- **PASS:** chart khớp GIF, spacing có easing, hold có lý do. **FAIL:** spacing
  đều toàn bộ, không hold ở impact, duration khai sai FPS thật.
- **Lỗi mẫu:** preview khai 12 FPS nhưng GIF chạy 80ms/frame (12.5 FPS) không
  ghi rõ.
- **Nguồn:** Williams, *The Animator's Survival Kit*, chương "It's All in the
  Timing and the Spacing": https://books.google.com/books?id=w1ADDQAAQBAJ
  (kiểm tra 2026-12-25). 12 nguyên tắc (timing, slow-in/out, arcs):
  https://www.adobe.com/in/creativecloud/roc/blog/video/animation-principles.html
  (kiểm tra 2026-12-25).

## Chương 5. `anticipation-impact-recovery` — Anticipation, impact, recovery

- **Mục tiêu:** action có chuẩn bị–va chạm–hồi phục, nối combo không giật.
- **Nội dung:** anticipation ngược hướng ngắn (windup kéo vai/hông); impact/
  contact giữ 1–2 frame đọc lực; follow-through phần lỏng tiếp tục sau thân;
  recovery về guard/idle cùng root/baseline; nối combo: recovery của đòn trước
  là anticipation của đòn sau, không teleport tay.
- **Bài tập:** chuỗi pose windup→cross_peak→retract→guard với mũi tên lực.
- **Bài kiểm tra:** ghi frame anticipation/impact/recovery + lý do số frame.
- **PASS:** đủ ba pha, impact có hold, recovery về đúng guard. **FAIL:** đấm
  không windup, impact trôi qua không hold, tay teleport khi retract.
- **Lỗi mẫu:** nắm tay từ peak biến mất về guard trong 1 frame không đường đi.
- **Nguồn:** Thomas & Johnston, *The Illusion of Life* (anticipation,
  follow-through/overlapping): https://www.lafilm.edu/blog/history-and-use-12-principles-of-animation/
  (kiểm tra 2026-12-25).

## Chương 6. `perspective-volume-rotation` — Phối cảnh, khối, xoay

- **Mục tiêu:** side-view nhất quán, khối không xẹp khi xoay hông–vai–ngực.
- **Nội dung:** dựng thân bằng khối (lồng ngực/hộp hông), trục hông/trục vai
  nghiêng ngược pha; foreshortening tay đấm hướng camera rút ngắn có chủ đích
  nhưng vẫn đủ vai–khuỷu–cổ tay–nắm; giáp vai/mảng vàng bám khối, không trôi
  trên bề mặt; đầu/mặt nạ giữ hướng nhìn; chân xa/gaần phân biệt bằng giá trị
  màu, không bằng thêm đoạn.
- **Bài tập:** 3 pose xoay (guard, windup, cross_peak) vẽ khối hộp ngực/hông +
  trục.
- **Bài kiểm tra:** đo góc trục vai/hông từng pose, kiểm mảng vàng bám đúng mặt
  khối.
- **PASS:** xoay đọc được, khối giữ thể tích, side-view nhất quán. **FAIL:**
  thân xẹp thành giấy, mảng giáp trôi, tay foreshorten mất khuỷu.
- **Lỗi mẫu:** ngực xoay mà lõi kim cương vẫn phẳng chính diện như dán sticker.
- **Nguồn:** Hampton, *Figure Drawing: Design and Invention* (khối/xoay);
  Williams, *The Animator's Survival Kit* (solid drawing, body language):
  https://books.google.com/books?id=w1ADDQAAQBAJ (kiểm tra 2026-12-25).

## Chương 7. `secondary-motion` — Chuyển động phụ

- **Mục tiêu:** giáp/vải/tóc/lửa/phản lực chuyển động phụ hỗ trợ, không che
  action chính.
- **Nội dung:** secondary action trễ pha 1–2 frame sau thân; mạch xanh/đèn
  lòng bàn tay sáng theo nhịp nhưng không tạo đoạn tay giả; phản lực thruster
  hướng ngược lực đẩy, tắt dần khi recovery; biên độ phụ nhỏ hơn action chính;
  idle: thở + mạch sáng là chuyển động phụ chính, không rung toàn thân.
- **Bài tập:** bảng pha chuyển động phụ cho idle 8 frame (thở, mạch xanh, đèn
  tay) theo frame.
- **Bài kiểm tra:** chỉ ra độ trễ pha và biên độ từng phần phụ.
- **PASS:** phụ trễ pha, nhỏ, không che tay/chân. **FAIL:** phụ cùng pha cứng,
  lửa/mạch sáng che nắm tay, phụ lớn hơn chính.
- **Lỗi mẫu:** vệt sáng lòng bàn tay kéo dài đọc thành đoạn tay thứ ba.
- **Nguồn:** Thomas & Johnston, *The Illusion of Life* (secondary action,
  overlapping): https://www.adobe.com/in/creativecloud/roc/blog/video/animation-principles.html
  (kiểm tra 2026-12-25).

## Chương 8. `pixel-clusters-palette-light-outline` — Pixel clusters, palette, ánh sáng, viền

- **Mục tiêu:** pixel thật: cluster có chủ đích, palette khóa identity, sáng/
  bóng/viền sạch, không nhiễu pixel.
- **Nội dung:** pixel cluster là nhóm pixel cùng màu liên tục; tránh orphan
  pixel (pixel lẻ) và jaggies (bậc thang gãy nhịp); palette Red Metal khóa:
  đỏ sẫm giáp, vàng mảng lớn, xanh mắt/lõi/mạch/đèn, mặt nạ vàng dài; một
  hướng sáng nhất quán, terminator sắc, ít màu; viền chọn lọc (sel-out) theo
  sáng, không viền đen đều mọi phía; identity-lock: tỉ lệ/mảng màu so mẫu gốc
  từng frame; sửa từng pixel phần chuyển động, phần tĩnh giữ nguyên tọa độ.
- **Bài tập:** một frame idle tĩnh: bảng palette (mã màu + vai trò), đếm cluster
  lớn, đánh dấu orphan pixel đã sửa.
- **Bài kiểm tra:** so frame với mẫu gốc cạnh nhau (side-by-side), kiểm palette
  không màu lạ, không orphan/jaggies rõ.
- **PASS:** cluster sạch, palette đúng identity, sáng nhất quán. **FAIL:**
  nhiễu pixel lẻ, màu lạ, viền đen đều, đậm người/mất mảng vàng.
- **Lỗi mẫu:** rắc pixel sáng lẻ trên giáp đỏ thành nhiễu, mất khối.
- **Nguồn:** Pedro Medeiros (Saint11), "How to start making pixel art #2 —
  Cluster sketching and painting":
  https://forge.codework-orange.com/NebulaTales/learning_material/media/commit/d446f689d37e191a6683fbdebb4a5f4e75c7aa80/pixel_art/pixel_art_tutorial/Pedro%20Medeiros%20-%20Cluster%20sketching%20and%20painting.pdf
  và "#4 — Basic Shading":
  https://forge.codework-orange.com/NebulaTales/learning_material/media/commit/cc9be78a63d6b6bed5d11f9b59eaf01ce782a19a/pixel_art/pixel_art_tutorial/Pedro%20Medeiros%20-%20Basic%20Shading.pdf
  (kiểm tra 2026-12-25).

## Chương 9. `reference-reading` — Đọc reference/mocap/video

- **Mục tiêu:** trích keyframe từ reference đúng tỉ lệ/root/baseline, ghi nguồn
  + license/credit, không trace sai.
- **Nội dung:** chọn keyframe theo cực trị (windup/peak/retract), không lấy
  frame mờ giữa chừng làm key; khóa root/baseline/tỉ lệ trước khi chép pose;
  chiếu side-view: bỏ trục sâu có ghi chú, không bịa khớp khuất; ghi nguồn,
  ngày kiểm tra, license/credit; mocap CMU: dữ liệu miễn phí cho nghiên cứu/
  sản phẩm thương mại, không bán lại dữ liệu trực tiếp, ghi acknowledgment
  NSF EIA-0196217 khi công bố kết quả dùng dữ liệu.
- **Bài tập:** trích 6 keyframe từ một reference (mocap/video/ảnh), bảng
  nguồn/license + root/baseline từng keyframe.
- **Bài kiểm tra:** đối chiếu keyframe với nguồn: pose khớp, tỉ lệ không méo,
  credit đủ.
- **PASS:** keyframe đúng cực trị, root/baseline khóa, nguồn/license rõ.
  **FAIL:** trace sai tỉ lệ, lấy frame giữa làm peak, thiếu credit/license.
- **Lỗi mẫu:** chép pose mocap nhưng kéo dài tay theo canvas làm sai reach.
- **Nguồn:** CMU Graphics Lab Motion Capture Database:
  https://mocap.cs.cmu.edu/ (kiểm tra 2026-12-25). Williams, *The Animator's
  Survival Kit* (live action reference):
  https://books.google.com/books?id=w1ADDQAAQBAJ (kiểm tra 2026-12-25).

## Chương 10. `onion-skin-self-review` — Onion-skin và tự kiểm

- **Mục tiêu:** quy trình vẽ/sửa từng pixel có onion-skin và tự kiểm trước khi
  nộp QA, bằng chứng truy lại được.
- **Nội dung:** khóa canvas/root/baseline/tỉ lệ; onion-skin frame trước (và
  sau nếu có), sửa từng pixel phần chuyển động, phần tĩnh giữ tọa độ; cấm
  transform/tween/warp frame cũ; tự kiểm bắt buộc: GIF thường + GIF chậm
  0.25x, contact sheet tách ô, crop thân trên từng frame, overlay skeleton đếm
  2 tay/2 chân từng frame, side-by-side mẫu gốc; file nguồn/layer
  (.aseprite/.piskel hoặc script + layer PNG) nộp kèm; lỗi tự phát hiện thì
  sửa trước nộp, ghi vào self_check, không giấu.
- **Bài tập:** một vòng idle thử 4 frame bằng onion-skin (chưa phải pilot 8
  frame) kèm GIF thường/chậm + contact sheet + overlay.
- **Bài kiểm tra:** checklist tự kiểm ký từng mục + sha256 từng file bằng chứng.
- **PASS:** đủ bằng chứng, overlay đếm đúng, GIF chậm không giật/teleport.
  **FAIL:** thiếu GIF chậm/overlay/file nguồn, frame dính ô, root dịch.
- **Lỗi mẫu:** chỉ nộp GIF thường tốc độ cao che lỗi 3 tay ở frame giữa.
- **Nguồn:** Aseprite onion skinning (F3, frame trước/sau): tổng quan truy lại
  được https://neverknights.de/en/tutorials/pixel-art-walk-cycle/
  (kiểm tra 2026-12-25).

## Chương 11. `character-design-sheet` — Thiết kế nhân vật: identity lock, turnaround, bản thiết kế tĩnh

- **Mục tiêu:** sản xuất bản thiết kế tĩnh đầy đủ, cùng một nhân vật ở mọi
  góc/chi tiết, đủ tay/chân/góc phải, trước khi vẽ animation/splash.
- **Nội dung:** identity lock từng nhân vật (silhouette, tỉ lệ đầu/thân/chân,
  mặt, tóc/mũ, trang phục/giáp/vũ khí, dấu hiệu bất đối xứng ghi rõ phía
  trái/phải của nhân vật); turnaround 6 góc theo thứ tự cố định: trước,
  3/4 trái, trái, 3/4 phải, phải, sau — cùng pose trung tính, cùng tỉ lệ,
  không phối cảnh làm méo số đo; đường gióng ngang chung: đỉnh đầu, mắt, cằm,
  vai, hông, gối, cổ chân, baseline; giải phẫu/tỉ lệ và số đo ghi số:
  chiều cao tổng, rộng vai, rộng hông, dài chân (đơn vị px trên hệ quy chiếu
  chung); mặt/biểu cảm (trung tính + biểu cảm đặc trưng, mắt/mày/miệng khớp
  identity); bàn tay đủ ba trạng thái nắm/mở/cầm vũ khí, đếm ngón; chân/giày
  trước-ngang-sau; trang phục/giáp/vũ khí vẽ đủ mặt trước/sau, chi tiết bất
  đối xứng không bị lật phía; bảng màu mã hex từng mảng chính/phụ/điểm nhấn;
  hệ quy chiếu chung cho mọi nhân vật: canvas 256x256, pivot (128,240),
  baseline y=240; bố cục bản thiết kế thống nhất mọi nhân vật (turnaround một
  hàng, chi tiết mặt/tay/chân/vũ khí một hàng, palette + số đo một cột);
  không đưa animation/tư thế đánh vào bản thiết kế tĩnh.
- **Bài tập:** một bản thiết kế thử cho một nhân vật đã có identity rõ
  (turnaround 6 góc + mặt/tay/chân/vũ khí + palette hex + bảng số đo) trên
  canvas 256x256 pivot (128,240) baseline y=240.
- **Bài kiểm tra:** bảng đối chiếu từng góc: chiều cao/vai/hông/chân đo lại
  bằng số, đếm tay/chân/ngón/khớp từng góc, kiểm chi tiết bất đối xứng đúng
  phía, palette khớp mã hex đã khai.
- **PASS:** 6 góc cùng một nhân vật, đường gióng khớp, số đo nhất quán mọi
  góc, đủ tay/chân/góc phải, palette hex đủ. **FAIL:** thiếu góc phải, nhân
  vật đổi mặt/tỉ lệ giữa các góc, chi tiết bị lật phía, số đo lệch không giải
  thích, đưa pose đánh vào bản tĩnh.
- **Lỗi mẫu:** vẽ góc trái rồi lật ngang thành góc phải làm dấu hiệu bất đối
  xứng nhảy phía và tay cầm vũ khí đổi tay.
- **Nguồn:** Bake3D, *Character Turnaround Sheet: How to Make One for 3D*
  (góc trước/3-4/ngang/sau, đường gióng đỉnh đầu-mắt-cằm-vai-hông-gối-chân,
  cùng pose/tỉ lệ, vẽ phẳng không phối cảnh):
  https://bake3d.ai/guides/character-turnaround-sheet (kiểm tra 2026-12-25).

## Chương 12. `splash-art-16x9` — Splash art: bố cục, ánh sáng, kể chuyện bằng hình

- **Mục tiêu:** splash art 16:9 khóa identity nhân vật, đọc được câu chuyện
  và điểm nhấn ngay ở thumbnail, không phá giải phẫu/tỉ lệ đã khóa ở
  chương 11.
- **Nội dung:** câu chuyện một câu (nhân vật + hành động + tâm trạng) trước
  khi vẽ; tối thiểu 3 thumbnail bố cục khác nhau (phối cảnh/góc máy/điểm
  nhấn khác nhau), chọn bằng lưới 1/3 và đường dẫn mắt; giải phẫu/tư thế động
  vẫn đếm đủ tay/chân/khớp, silhouette đọc được khi thu nhỏ; phối cảnh nhất
  quán một hệ (đường chân trời/điểm tụ khai rõ), tiền cảnh-trung cảnh-hậu
  cảnh tách lớp; ánh sáng/màu: nguồn sáng chính/phụ khai vị trí, tương phản
  ấm-lạnh hoặc bổ túc có chủ đích, kiểm tra thang xám (value) nhân vật không
  chìm vào nền; VFX dẫn mắt về nhân vật, không che mặt/tay/vũ khí; khóa
  identity: mặt, trang phục/giáp/vũ khí, palette khớp bản thiết kế chương 11;
  tỉ lệ ảnh nền máy tính 16:9, vùng an toàn cho icon/UI không che mặt nhân vật.
- **Bài tập:** 3 thumbnail bố cục 16:9 cho một nhân vật + 1 bản màu thử
  (color script) kèm bản thang xám, ghi câu chuyện một câu và nguồn sáng.
- **Bài kiểm tra:** thu nhỏ thumbnail còn đọc được nhân vật/hành động, đếm
  tay/chân/khớp, đối chiếu identity/palette với bản thiết kế, kiểm vùng an
  toàn 16:9.
- **PASS:** bố cục có điểm nhấn rõ, identity/anatomy giữ nguyên, sáng/màu có
  hệ, VFX không che chi tiết khóa. **FAIL:** nhân vật đổi mặt/trang phục,
  thừa/thiếu tay chân, nền nuốt nhân vật ở thang xám, VFX che mặt, sai tỉ
  lệ 16:9.
- **Lỗi mẫu:** vẽ VFX lửa phủ kín nửa thân làm mất tay cầm vũ khí và đọc
  thành chi thừa.
- **Nguồn:** shhona, *Splash Art Tutorial* (CLIP STUDIO TIPS: splash art kể
  chuyện nhân vật, tối thiểu 3 sketch bố cục/phối cảnh, lưới 1/3, ít nhất hai
  nguồn sáng, thử tương phản màu):
  https://tips.clip-studio.com/en-us/articles/6907 (kiểm tra 2026-12-25).

---

## Manifest mẫu (nộp trên PR #200 sau merge `main`)

```json
{
  "event_id": "content-red-metal-anatomy-pixel-idle-20261225-2200",
  "role": "Character/Content",
  "doc_path": "docs/animation/animation-curriculum.md",
  "doc_version": "1.1.0",
  "doc_sha256": "<khớp registry>",
  "main_sha": "<SHA merge tài liệu vào main>",
  "chapters": [
    {
      "chapter_id": "anatomy-proportions-joints",
      "read_receipt": {"read_at": "<ISO8601+07:00>", "source": "git-main", "sha256_verified": true},
      "exercise": {"path": "assets/red_metal/pilot_pixel_idle/curriculum/ch01-exercise.png", "sha256": "<64 hex>", "self_check": "pass"},
      "test": {"path": "assets/red_metal/pilot_pixel_idle/curriculum/ch01-test.md", "sha256": "<64 hex>", "self_check": "pass"},
      "qa_verdict": {"comment_id": null, "exact_head": null, "result": "pending"}
    }
  ],
  "qa_overall": {"comment_id": null, "exact_head": null, "result": "pending"},
  "relearning_incidents": []
}
```

Manifest thật phải đủ 12 chương theo registry. `qa_verdict.result` chỉ nhận
`pass` khi QA đã chấm PASS exact-head; `pending`/`fail` làm validator exit
khác 0 và pilot vẫn khóa.

## Changelog

- `1.1.1` (2026-12-25): sửa stale relearning apply-now 10 -> 12 chương
  khớp registry v1.1.0 (QA FAIL PR #227 exact-head `992cb16`, verdict
  8071332628, Lead AMEND 8071386251, Issue #141); validator khóa khi
  verdict exact-head lệch head kỳ vọng và từ chối `comment_id` kiểu
  bool, kèm fault-injection tests. Chưa lưu bền cho tới QA PASS
  exact-head mới + Lead merge `main`.
- `1.1.0` (2026-12-25): thêm chương 11 `character-design-sheet`
  (identity lock/turnaround 6 góc/số đo/palette hex/canvas 256x256 pivot
  (128,240) baseline y=240) và chương 12 `splash-art-16x9` (bố cục/ánh
  sáng/kể chuyện/VFX/identity/16:9) theo Lead AMEND 8070369391 +
  8070522990 (Issue #141); checkpoint curriculum 00:00, kiểm tra học 02:00,
  DONE/BLOCKED bản thiết kế + splash 5 nhân vật 06:00 26/12/2026, chỉ làm
  sau QA PASS toàn bộ + validator exit 0. Chưa lưu bền cho tới QA PASS
  exact-head + Lead merge `main`.
- `1.0.0` (2026-12-25): bản đầu — 10 chương, registry + validator
  fault-injection, Relearning gate + incident hạt giống, áp dụng cho Red Metal
  pixel idle pilot (Issue #141). Chưa lưu bền cho tới QA PASS exact-head +
  Lead merge `main`.
