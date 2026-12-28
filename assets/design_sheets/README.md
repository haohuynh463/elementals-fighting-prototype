# Design sheets 5 nhân vật — Character/Content

- event_id: `content-design-sheet-5chars-production-20261226-0955`
- Issue: #141; ASSIGN 8082862790; CLAIM 8083107398
- Căn cứ identity/số đo/palette: `docs/animation/design-sheet-prep-5chars.md`
  (prep PR #248, kế thừa bài exam đã QA PASS). Manifest
  `design_sheets_manifest.json` đúng schema visual-gate (PR #250,
  `schema_version: 1`, không field thừa) — validator local exit 0 trước khi nộp.
- Mỗi nhân vật: 1 file nguồn SVG (vector, sửa được) + 1 ảnh PNG 1600x980
  render từ cùng nguồn. Sheet gồm turnaround 6 góc
  trước/3-4 trái/trái/3-4 phải/phải/sau (ô 256x256, pivot (128,240),
  baseline y=240, đường gióng đỉnh/cằm/vai/hông), mặt/biểu cảm,
  tay nắm/mở/cầm vũ khí, chân trước/ngang/sau, trang phục-giáp-vũ khí
  trước/sau, palette hex, bảng số đo, checklist đếm khớp.
- Pose trung tính đứng, không animation/tư thế đánh trong sheet tĩnh.
  Chi tiết bất đối xứng đúng phía, không flip góc: kiếm tay phải Kael,
  sách tay trái Selene (góc sau đảo phía người xem), lõi/đèn Rion,
  trục khom Raka, mảng đá Doro.
- Chưa gửi preview cho Hào trước QA visual PASS exact-head; không merge
  PR #200; `official_percent` giữ null. Chi tiết + sha256 từng file:
  `docs/animation/design-sheet-5chars.md`.
