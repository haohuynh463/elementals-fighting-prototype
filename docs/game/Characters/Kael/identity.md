# Kael — "Kiếm Lửa" — Identity

**Trạng thái:** Identity-lock hình tượng đã ghi trong design-sheet prep
(`docs/animation/design-sheet-prep-5chars.md`, PR #248). Palette dưới đây
là hex chuẩn bị để vẽ nhất quán, phải được QA visual gate xác nhận trên
bản vẽ thật, chưa phải palette khóa cuối. Kỹ năng, số cân bằng và
animation của Kael CHƯA CHỐT trong tài liệu này. Design sheet/splash art
chính thức chưa được tuyên bố đạt chuẩn tại đây.

## Vai trò

Hiệp sĩ lửa cầm kiếm lửa (nguồn: ASSIGN Issue #259 comment 8110929232,
27/12/2026). Vai trò gameplay chi tiết, bộ kỹ năng và cơ chế riêng:
CHƯA CHỐT, không suy ra từ hình tượng.

## Identity-lock hình tượng

- Silhouette: kiếm là đường chéo phụ, thân vẫn đếm 2 tay; lửa chỉ ở lưỡi
  kiếm + điểm nhấn, giáp không nhuộm lửa toàn thân, vệt lửa không che nắm.
- Mặt/biểu cảm: trung tính, quyết liệt khi chém (chỉ biểu cảm, không pose
  đánh trong ô turnaround), bị thương.
- Tay: tay phải của nhân vật cầm kiếm, nắm quanh chuôi, ngón cái đúng
  phía; tay trái mở/nắm đối chứng. Góc phải thấy chuôi+lưỡi, góc trái thấy
  lưng tay cầm. Chân trụ khóa baseline.
- Số đo identity-lock (canvas 256x256, pivot (128,240), baseline y=240):
  cao 200px, đỉnh đầu y=40, vai rộng 56px, hông rộng 38px, chân
  hông→baseline 98px, đầu cao 27px.
- Palette chuẩn bị (chốt lại ở QA visual gate, không đổi identity): giáp
  than chì `#2E2A33`, viền đồng `#8C5A2B`, lửa lõi `#FFD23F`, lửa giữa
  `#F07F13`, lửa rìa `#C33D12`; da/bóng phụ ghi hex khi vẽ. Không dùng
  đỏ/vàng identity của Rion làm màu chính.
- Chi tiết bất đối xứng khóa: kiếm lửa cầm tay phải của nhân vật; không
  flip góc trái thành góc phải.

## Nguồn đối chiếu

- Identity-lock/số đo/palette chuẩn bị:
  `docs/animation/design-sheet-prep-5chars.md` mục 2–3 (kế thừa bài exam
  đã QA PASS, PR #233 comment 8079501280); ghi chú palette chuẩn bị phải
  qua QA visual gate ở cuối mục 3 của cùng file.
- Tên gọi/vai trò hiệp sĩ lửa: ASSIGN Issue #259 comment 8110929232.
- Chỉ nhân vật lấy cảm hứng từ series Elementals của chierit; thông số/cơ
  chế/cân bằng là của dự án (comment 8095507530). License/credit chi tiết
  của asset Kael: CHƯA CHỐT trong file này, xem CREDITS.md/ROSTER.md hiện
  hành, không tự suy ra điều kiện phát hành.

## Chưa chốt

- Bộ kỹ năng và cơ chế riêng: CHƯA CHỐT, chưa tạo skills file trong đợt
  này.
- Số cân bằng (HP/ATK/tốc độ/cooldown/scaling): CHƯA CHỐT.
- Animation file riêng, balance file riêng, assets-license file riêng:
  chưa tạo trong đợt này.
- Palette khóa cuối: chờ QA visual gate xác nhận trên bản vẽ thật.
- Splash art/design sheet chính thức: chờ QA visual gate, chưa tuyên bố
  đạt chuẩn tại đây.
