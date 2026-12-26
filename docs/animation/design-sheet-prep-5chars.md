# Design-sheet prep 5 nhân vật + splash/idle bước sau — Character/Content

- event_id: `content-manifest-unlock-design-sheet-prep-20261226-0835`
- work_key: `content:art:manifest-unlock-design-sheet-prep:v1`
- Issue: #141; ASSIGN 8081434633; CLAIM 8081730939
- Căn cứ mở khóa: QA PASS 12/12 chương + overall, PR #233 exact-head
  `e4e80124e0341eab650262f1bae7d540b9bb7514`, comment 8079501280;
  manifest/registry cập nhật cùng PR này, validator exit 0 (bằng chứng trong
  `learning-receipts/content-curriculum-exam-20261226.json`).
- Trạng thái tài liệu này: **chuẩn bị/spec để vẽ**, chưa phải art đạt chuẩn,
  chưa gửi Hào preview, không đổi hình tượng/tỉ lệ/nét vẽ đã chốt, không
  merge PR #200. Vẽ chính thức chỉ sau QA visual gate; Rion idle/preview và
  merge PR #200 vẫn chờ Hào duyệt preview theo ASSIGN.

## 1. Hệ quy chiếu thống nhất (mọi nhân vật, mọi góc)

- Canvas từng ô turnaround: `256x256`, pivot `(128,240)`, baseline `y=240`.
  Trục x tăng sang phải, y tăng xuống. Pose trung tính đứng, không pose đánh
  trong bản tĩnh, không phối cảnh làm méo số đo.
- Đường gióng ngang bắt buộc vẽ mờ qua cả 6 ô: đỉnh đầu, mắt, cằm, vai,
  hông, gối, cổ chân, baseline `y=240`. Sai lệch số đo giữa các góc cho phép
  tối đa `2px` do cluster; lệch hơn phải ghi lý do hoặc vẽ lại.
- Turnaround 6 góc cố định, thứ tự không đổi: trước / 3-4 trái / trái /
  3-4 phải / phải / sau. "Trái/phải" là phía của nhân vật. Cấm lật (flip)
  góc trái thành góc phải: chi tiết bất đối xứng phải vẽ lại đúng phía.
- Đếm khớp chuẩn mọi góc: 2 vai, 2 khuỷu, 2 cổ tay, 2 nắm (5 ngón/tay,
  ngón cái đúng phía), 2 hông, 2 gối, 2 cổ chân, 2 bàn chân. Bất kỳ mảng
  giáp/vũ khí/áo nào đọc thành tay/chân thứ ba đều FAIL.
- Mỗi nhân vật một hàng sheet gồm: 6 ô turnaround + ô mặt/biểu cảm + ô tay
  (nắm / mở / cầm vũ khí) + ô chân (trước/ngang/sau) + ô trang phục-giáp-vũ
  khí tách lớp (trước/sau) + bảng palette hex + bảng số đo. Ghi tên nhân vật,
  event_id, ngày, người vẽ trên sheet; file nguồn giữ layer, bản nộp kèm
  contact sheet + sha256 từng file bằng chứng.

## 2. Số đo identity-lock (px, đỉnh đầu → baseline y=240)

Số đo kế thừa nguyên văn bài exam đã QA PASS (chương 1/11), không tự đổi:

| Nhân vật | Cao | Đỉnh đầu y | Vai rộng | Hông rộng | Chân hông→baseline | Đầu cao | Khóa bất đối xứng |
|---|---|---|---|---|---|---|---|
| Rion "Lõi Đỏ" | 208 | 32 | 52 | 36 | 104 | 26 | Lõi kim cương xanh giữa mảng vàng ngực; đèn xanh cả hai lòng bàn tay; mặt nạ vàng dài; cao thon — đậm người/chân ngắn là FAIL |
| Kael "Kiếm Lửa" | 200 | 40 | 56 | 38 | 98 | 27 | Kiếm lửa cầm tay phải của nhân vật; góc phải thấy chuôi+lưỡi, góc trái thấy lưng tay cầm |
| Selene "Người Giữ Sách Cấm" | 196 | 44 | 48 | 40 | 94 | 27 | Sách cấm ôm tay trái của nhân vật, khóa/gáy sách đúng phía mọi góc; tay phải rảnh thi triển |
| Raka "Kẻ Rình Gió" | 148 (đỉnh lưng y92, đầu y104) | 104 (đầu) | 54 (khom) | 42 | 62 | 30 | Lùn + khom: trục thân nghiêng ~28° về trước, gối luôn gập, đầu thấp hơn đỉnh lưng; đứng thẳng cao bằng Rion là FAIL identity |
| Doro "Núi Đá" | 204 | 36 | 78 | 58 | 88 | 30 | Khối đá vai/hông rộng có chủ đích, đầu nhỏ so vai nhưng đủ mặt; độ rộng của Doro không áp cho Rion |

Đường gióng suy từ số đo (ghi trên sheet, đo lại khi vẽ): cằm = đỉnh đầu +
cao đầu; hông y = 240 − dài chân; gối y ≈ hông y + dài chân/2 (Raka gối gập
nên đo theo chuỗi khớp thật, không ép thẳng); vai y nằm giữa cằm và hông,
ghi số đo thật từng nhân vật trong bảng đo lại. Cổ tay khi buông ngang hông,
đầu ngón tay tới giữa đùi, khuỷu ngang eo (trừ tay cầm vũ khí/ôm sách và
trục khom của Raka — ghi rõ ngoại lệ trên sheet).

## 3. Identity-lock từng nhân vật

### Rion "Lõi Đỏ"
- Silhouette: cao thon, đầu nhỏ, tay/chân dài; mặt nạ vàng dài; giáp đỏ sẫm;
  mảng vàng lớn ở ngực trên/bắp tay/cẳng tay/gối; lõi ngực kim cương xanh
  trong mảng vàng; mạch xanh mảnh; đèn xanh lòng bàn tay; mắt xanh.
- Mặt/biểu cảm: trung tính, tập trung (mắt hẹp), bị thương (mặt nạ nứt nhẹ
  không đổi hình mặt nạ). Mảng vàng ngực không được buông thành đoạn thứ ba.
- Tay: nắm thủ dọc gần cằm, nắm mở khoe đèn lòng bàn tay, tay cầm vũ khí
  (nếu có) không che đèn. Chân: giày/giáp chân trước-ngang-sau, đế bám
  baseline phẳng, cấm ba lê.
- Palette khóa (exam chương 8): giáp đỏ sẫm `#7A1E22`, đỏ sáng `#A83232`,
  vàng mảng `#D9A441`, vàng sáng `#F2C96B`, xanh mắt/lõi `#35D0E6`, xanh
  mạch/đèn `#1FA8C9`, mặt nạ vàng dài `#C9973F`, bóng sâu `#3A1216`.
  Một hướng sáng trên-trái; màu ngoài palette là FAIL.

### Kael "Kiếm Lửa"
- Silhouette: kiếm là đường chéo phụ, thân vẫn đếm 2 tay; lửa chỉ ở lưỡi
  kiếm + điểm nhấn, giáp không nhuộm lửa toàn thân, vệt lửa không che nắm.
- Mặt/biểu cảm: trung tính, quyết liệt khi chém (chỉ biểu cảm, không pose
  đánh trong ô turnaround), bị thương. Tay phải cầm kiếm: nắm quanh chuôi,
  ngón cái đúng phía; tay trái mở/nắm đối chứng. Chân trụ khóa baseline.
- Palette chuẩn bị (chốt lại ở QA visual gate, không đổi identity): giáp
  than chì `#2E2A33`, viền đồng `#8C5A2B`, lửa lõi `#FFD23F`, lửa giữa
  `#F07F13`, lửa rìa `#C33D12`, da/bóng phụ ghi hex khi vẽ. Không dùng
  đỏ/vàng identity của Rion làm màu chính.

### Selene "Người Giữ Sách Cấm"
- Silhouette: sách là khối chữ nhật ôm tay trái, nằm trong khoảng tay–thân,
  không thay thế cẳng tay; khuỷu trái gập sát sườn; tay phải rảnh.
- Mặt/biểu cảm: trung tính, tập trung đọc/thi triển, hoảng khi sách mở.
  Tay trái đỡ gáy sách (ngón dưới gáy, ngón cái trên bìa), tay phải mở thi
  triển; trang sách không che mặt/tay. Khóa/gáy sách đúng phía cả 6 góc.
- Palette chuẩn bị: bìa sách tím sẫm `#3B2440`, trang giấy ngà `#E8DCC0`,
  ánh sáng sách `#7E6BD8`, áo choàng `#26324A`, điểm nhấn bạc `#B9C2CC`.
  Ánh sáng sách không nhuộm mặt.

### Raka "Kẻ Rình Gió" (lùn, khom)
- Silhouette: thấp/khom đọc "rình" ngay ở thumbnail; trục thân ~28°, đầu
  thấp hơn đỉnh lưng, gối luôn gập; khăn/đuôi áo (nếu có) trễ sau lưng khom,
  không đọc thành tay/chân thừa.
- Mặt/biểu cảm: trung tính rình, nheo mắt theo gió, giật mình. Tay buông
  thấp gần đất nhưng chuỗi vai–khuỷu–cổ tay–nắm liên tục; chân gập sâu,
  bàn chân bám baseline.
- Palette chuẩn bị: gió xanh xám `#5E7484`, trắng bẩn `#D8D5C8`, da thuộc
  `#6B4A2F`, điểm nhấn gió `#9FD8D2`, bóng sâu `#2A343C`.

### Doro "Núi Đá"
- Silhouette: khối vai/hông rộng "núi", đầu tách khỏi vai bằng khoảng âm cổ;
  mảng đá vai không buông thành đoạn thứ ba; COM thấp, xoay ít góc hơn
  nhưng khối không xẹp giấy.
- Mặt/biểu cảm: trung tính trầm, gồng chắn, bị thương (vết nứt đá không đổi
  tỉ lệ đầu). Tay to nhưng khớp đếm đủ; chân ngắn hơn Rion theo số đo, đế
  rộng bám baseline.
- Palette chuẩn bị: đá xám `#6E6A63`, đá sáng `#9A948A`, đá bóng `#45413C`,
  nâu đất `#7A5A3A`, rêu điểm nhấn nhỏ `#5F7A45`. Không dùng đỏ/vàng Rion.

Palette Kael/Selene/Raka/Doro ở trên là hex chuẩn bị để vẽ nhất quán, phải
được QA visual gate xác nhận trên bản vẽ thật; nếu QA/Lead đổi hex thì cập
nhật sheet + ghi event, không tự đổi identity/tỉ lệ.

## 4. Checklist QA visual (đếm tay/chân/khớp — ký từng mục khi nộp)

- [ ] Đủ 6 góc trước/3-4 trái/trái/3-4 phải/phải/sau, cùng một nhân vật,
      đường gióng khớp, số đo cao/vai/hông/chân lệch ≤2px hoặc có ghi lý do.
- [ ] Đếm từng góc: 2 vai/2 khuỷu/2 cổ tay/2 nắm/5 ngón mỗi tay/ngón cái
      đúng phía; 2 hông/2 gối/2 cổ chân/2 bàn chân; không chi thứ ba.
- [ ] Chi tiết bất đối xứng đúng phía: kiếm tay phải Kael, sách tay trái
      Selene, lõi/đèn Rion, trục khom Raka, mảng đá Doro; không flip góc.
- [ ] Mặt/biểu cảm, tay nắm-mở-cầm vũ khí, chân trước-ngang-sau đủ ô;
      trang phục/giáp/vũ khí đủ mặt trước/sau.
- [ ] Palette khớp hex đã khai, một hướng sáng, không màu lạ/orphan/jaggies,
      viền không đen đều; Rion không đậm người, Raka không đứng thẳng.
- [ ] Thu nhỏ 25% silhouette còn đọc đúng nhân vật/hành động trung tính.
- [ ] File bằng chứng: contact sheet, overlay đếm khớp, sha256 từng file,
      ghi rõ nguồn/reference + license/credit nếu dùng reference ngoài
      (chưa xác minh thì ghi "chưa xác minh", không đoán license).

## 5. Bước sau QA visual gate (chưa làm trong slice này)

1. **Splash 16:9 từng nhân vật**: 3 thumbnail bố cục (1920x1080 quy chiếu,
   vùng an toàn icon/UI không che mặt) + 1 color script + bản thang xám;
   câu chuyện một câu (exam chương 12): Rion lõi ngực là điểm sáng nhất,
   Kael chém mở đường qua mưa tro, Selene mở sách giữa thư viện sụp, Raka
   khom trên mái gió kéo áo một hướng, Doro chắn cổng bụi đá rơi quanh chân.
   VFX không che mặt/tay/vũ khí; identity/palette khớp design sheet.
2. **Rion idle 8 frame onion-skin**: timing chart idle 8 frame (exam chương
   4/7/10), root `(128,240)` khóa, baseline `y=240`, mỗi frame vẽ mới thật —
   cấm transform/tween/warp/flip/scale/rotate frame cũ; nộp GIF thường +
   GIF chậm 0.25x + contact sheet + overlay đếm khớp + sha256. Chỉ bắt đầu
   sau QA visual gate của design sheet; preview/merge PR #200 chờ Hào duyệt.
3. Sai/quên kiến thức curriculum ở bất kỳ bước nào: dừng, ghi incident
   relearning, học lại chương liên quan, QA kiểm tra lại mới tiếp tục
   (quy tắc trong `animation-curriculum.md`).
