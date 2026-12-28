# Design sheet production 5 nhân vật — Character/Content

- event_id: `content-design-sheet-5chars-production-20261226-0955`
- work_key: `content:art:design-sheet-5chars-production:v1`
- Issue: #141; ASSIGN 8082862790 (2026-12-26T09:51:26+07:00);
  CLAIM 8083107398; checkpoint 2026-12-27T09:00+07:00;
  DONE/BLOCKED 2026-12-27T17:00+07:00.
- Bổ sung đã áp: 8082880464 (Rion idle/Attack01 guard-fix xếp hàng sau
  design-sheet + QA visual PASS, không làm chồng), 8082898455 (baseline
  60Hz-first), 8082921125 (chân sau Rion pivot mũi chân — áp cho guard-fix
  xếp hàng), 8082948275 (Rion đánh thường boxing, đòn cuối chưởng tia năng
  lượng xuyên thấu), 8083067037 (proposal tăng chất boxing chờ Hào duyệt —
  ghi ở mục 4, chưa khóa spec Skill 1).
- Trạng thái: bản nộp QA visual gate exact-head. Chưa gửi preview cho Hào
  trước QA visual PASS; không merge PR #200; `official_percent` null;
  không đụng file PR #248/#250/#252/#200.

## 1. Bàn giao

Trong `assets/design_sheets/`, mỗi nhân vật một sheet cùng bố cục:

| Nhân vật | Nguồn SVG | Ảnh PNG 1600x980 |
|---|---|---|
| Rion "Lõi Đỏ" | `rion_design_sheet.svg` | `rion_design_sheet.png` |
| Kael "Kiếm Lửa" | `kael_design_sheet.svg` | `kael_design_sheet.png` |
| Selene "Người Giữ Sách Cấm" | `selene_design_sheet.svg` | `selene_design_sheet.png` |
| Raka "Kẻ Rình Gió" | `raka_design_sheet.svg` | `raka_design_sheet.png` |
| Doro "Núi Đá" | `doro_design_sheet.svg` | `doro_design_sheet.png` |

Kèm `design_sheets_manifest.json` (schema visual-gate PR #250:
`schema_version: 1`, đúng 5 nhân vật, không field thừa; validator chạy
local exit 0, `{"ok": true, "errors": []}`) và `README.md` trong cùng thư mục.

Mỗi sheet gồm: turnaround 6 góc trước/3-4 trái/trái/3-4 phải/phải/sau,
mỗi ô canvas 256x256, pivot (128,240), baseline y=240, đường gióng ngang
đỉnh đầu/cằm/vai/hông xuyên 6 ô; ô mặt/biểu cảm (trung tính, tập trung,
bị thương); ô tay nắm/mở/cầm vũ khí; ô chân trước/ngang/sau; ô trang
phục-giáp-vũ khí tách lớp trước/sau; bảng palette hex; bảng số đo;
identity-lock + checklist đếm khớp. Pose trung tính đứng — không
animation, không tư thế đánh trong bản tĩnh; không đổi hình tượng/tỉ
lệ/nét vẽ đã chốt ở prep PR #248.

## 2. Số đo identity-lock (px, ô 256, đỉnh → baseline y=240)

| Nhân vật | Cao | Vai | Hông | Chân hông→baseline | Đầu |
|---|---|---|---|---|---|
| Rion | 208 | 52 | 36 | 104 | 26 |
| Kael | 200 | 56 | 38 | 98 | 27 |
| Selene | 196 | 48 | 40 | 94 | 27 |
| Raka | 148 (đỉnh lưng y92, đầu y104) | 54 (khom) | 42 | 62 | 30 |
| Doro | 204 | 78 | 58 | 88 | 30 |

Palette khóa theo prep PR #248 và ghi trên từng sheet + manifest
(Rion `#7A1E22 #A83232 #D9A441 #F2C96B #35D0E6 #1FA8C9 #C9973F #3A1216`;
Kael `#2E2A33 #8C5A2B #FFD23F #F07F13 #C33D12`;
Selene `#3B2440 #E8DCC0 #7E6BD8 #26324A #B9C2CC`;
Raka `#5E7484 #D8D5C8 #6B4A2F #9FD8D2 #2A343C`;
Doro `#6E6A63 #9A948A #45413C #7A5A3A #5F7A45`).
Một hướng sáng trên-trái; màu ngoài palette là FAIL.

## 3. Tự kiểm đếm khớp (trước khi nộp, từng sheet)

- [x] Đủ 6 góc đúng thứ tự, cùng một nhân vật, đường gióng khớp,
  số đo cao/vai/hông/chân đúng bảng identity-lock (lệch ≤2px).
- [x] Đếm từng góc: 2 vai/2 khuỷu/2 cổ tay/2 nắm, 5 ngón mỗi tay ở ô tay,
  ngón cái đúng phía; 2 hông/2 gối/2 cổ chân/2 bàn chân đế phẳng bám
  baseline; không mảng giáp/vũ khí/áo đọc thành tay/chân thứ ba.
- [x] Bất đối xứng đúng phía, không flip: kiếm lửa tay phải Kael (góc
  trước ở phía trái người xem, góc sau ở phía phải người xem), sách cấm
  tay trái Selene (góc trước phía phải người xem, góc sau ló phía trái
  người xem, khóa/gáy đúng phía), lõi kim cương xanh + đèn lòng bàn tay
  Rion, trục khom ~28° + đầu thấp hơn đỉnh lưng Raka, mảng đá vai/hông
  rộng Doro.
- [x] Mặt/biểu cảm, tay nắm-mở-cầm, chân trước-ngang-sau, trang
  phục/giáp/vũ khí trước/sau đủ ô.
- [x] Thu nhỏ 25% silhouette còn đọc đúng nhân vật; Rion cao thon không
  đậm người, Raka lùn/khom không đứng thẳng.
- Nguồn/reference: chỉ spec nội bộ prep PR #248, không dùng asset/reference
  ngoài nên không phát sinh license/credit ngoài.

## 4. Baseline 60Hz + spec Rion ghi kèm (8082898455, 8082948275, 8083067037)

- Baseline hiện tại máy 60Hz: gameplay 60 FPS, animation sprite nền
  12 FPS; Rion idle 8–12 frame, Attack01 9–12 frame; không sản xuất
  frame 24 FPS; tối ưu 120Hz là backlog sau cổng hạ tầng.
- Rion đánh thường style boxing: guard che cằm, footwork, chân sau pivot
  trên mũi chân, chuyển trọng tâm, chuỗi lực chân→hông→thân→vai→tay;
  đòn cuối combo chưởng tia năng lượng xuyên thấu (VFX tách sprite/hitbox,
  không che nhân vật/đối thủ, không tạo cảm giác thừa tay).
- Proposal chờ Hào duyệt (8083067037, chưa khóa): đánh thường
  jab→cross→uppercut→chưởng tia; Skill 1 chọn A slip/parry counter hoặc
  B Dempsey-roll; Skill 2 boxing step/thruster dash + overhand; Ultimate
  chuỗi jab-cross-hook-uppercut + pháo lõi ngực; nội tại footwork + nhiệt
  động cơ. Chỉ sau khi Hào chốt mới thành spec khóa và giao canonical sau
  cổng design-sheet/guard-fix, không giao chồng.

## 5. sha256 bằng chứng (file nộp trong PR này)

```
2b62909aa2f22a35e95e7f030d12d9eadcef2af9f2f24ad68328582cd7de653c  design_sheets_manifest.json
27b7f556aca4d5f56998284a7c1e691f2339a1cee549273d205315d101e9b91a  rion_design_sheet.png
a5d287c90a5be355e7f208135b3af9c79f0fbbea306c5471e6a445f3ba3519fa  rion_design_sheet.svg
00c1384148435e1b81800640a2091576c5c2aa1906804577970a947e1ff7be18  kael_design_sheet.png
87ba50b1f7e2d6bdac8128dec02455879a06430c75271ba5e2e3f6e6b80ef02b  kael_design_sheet.svg
c190bc7bf95a0e46dfb5dfe7d56cf4aa348ddbe7994f03cd4fef253301a21452  selene_design_sheet.png
4dfcadb8f6d3eaaa4a443c58c766c49f8c4900edad35c62b7b9bcac0f7d59670  selene_design_sheet.svg
986f31529905fd4da1ffe19d90083b249e60bf7fe0609f0b9f720cce742185f0  raka_design_sheet.png
de2dcff0d4dcb5a7c503f63b615739f626f61f40c708902b0bec90f59a4d7ddc  raka_design_sheet.svg
bad2ded66f4b9e3fd10b86f5fed316ff0ea50807e97d092cede693f1b5dac041  doro_design_sheet.png
156939ba4ec7f6e223db5ec730fceb112a92c934a3109c61129ec7f63c58b84b  doro_design_sheet.svg
```

## 6. Bước sau

QA visual gate exact-head trên PR này; chỉ sau QA PASS + Lead merge mới
mở các slice xếp hàng (splash/Rion idle, Rion idle + Attack01 guard-fix).
Không tự merge, không tự verdict PR của mình.
