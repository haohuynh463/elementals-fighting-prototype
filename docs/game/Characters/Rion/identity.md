# Rion — "Lõi Đỏ" — Identity

**Trạng thái:** Identity-lock đã chốt trong design-sheet prep
(`docs/animation/design-sheet-prep-5chars.md`, PR #248) và bộ kỹ năng đã
chốt 26/12/2026 (xem [skills.md](skills.md)). Số cân bằng CHƯA CHỐT.
Design sheet/splash art chính thức chưa được tuyên bố đạt chuẩn trong tài
liệu này.

**Prototype v2 (30/12/2026, branch `lead/rion-integration-v2`):** Rion được
tích hợp vào prototype với hướng hình tượng mới Hào duyệt 30/12/2026 — giáp
máy **đen toàn thân đồ sộ, mắt đỏ, lõi ngực đỏ, điện Quá Tải đỏ** quanh hai
nắm đấm — thay tông đỏ/vàng + điện cyan của identity-lock cũ ở dưới cho bản
chơi thử này; cơ chế kỹ năng không đổi. Đây là hướng prototype, chưa tuyên
bố thay canonical chính thức trên `main` khi chưa QA exact-head + merge.
Chi tiết: [animation.md](animation.md), [balance.md](balance.md),
[assets-license.md](assets-license.md), [integration.md](integration.md).

## Vai trò

Đấu sĩ giáp máy tầm gần, cơ động, sát thương chính từ đánh thường, phải áp
sát liên tục và quản lý Quá tải (nguồn: `skills.md`, bản chốt 26/12/2026).

## Identity-lock hình tượng

- Silhouette: cao thon, đầu nhỏ, tay/chân dài; mặt nạ vàng dài; giáp đỏ
  sẫm; mảng vàng lớn ở ngực trên/bắp tay/cẳng tay/gối; lõi ngực kim cương
  xanh trong mảng vàng; mạch xanh mảnh; đèn xanh lòng bàn tay; mắt xanh.
  Đậm người/chân ngắn là FAIL identity.
- Mặt/biểu cảm: trung tính, tập trung (mắt hẹp), bị thương (mặt nạ nứt nhẹ
  không đổi hình mặt nạ). Mảng vàng ngực không được buông thành đoạn thứ ba.
- Tay: nắm thủ dọc gần cằm, nắm mở khoe đèn lòng bàn tay. Chân: giày/giáp
  chân trước-ngang-sau, đế bám baseline phẳng, cấm ba lê.
- Số đo identity-lock (canvas 256x256, pivot (128,240), baseline y=240):
  cao 208px, đỉnh đầu y=32, vai rộng 52px, hông rộng 36px, chân
  hông→baseline 104px, đầu cao 26px.
- Palette khóa: giáp đỏ sẫm `#7A1E22`, đỏ sáng `#A83232`, vàng mảng
  `#D9A441`, vàng sáng `#F2C96B`, xanh mắt/lõi `#35D0E6`, xanh mạch/đèn
  `#1FA8C9`, mặt nạ vàng dài `#C9973F`, bóng sâu `#3A1216`. Một hướng sáng
  trên-trái; màu ngoài palette là FAIL.
- Chi tiết bất đối xứng khóa: lõi kim cương xanh giữa mảng vàng ngực; đèn
  xanh cả hai lòng bàn tay; mặt nạ vàng dài.

## Bộ kỹ năng đã chốt (tối 26/12/2026)

- Combo đánh thường: Jab phải -> Jab trái -> Cross phải -> laser
  trái tê liệt 0,25s; laser đòn 4 là bảo hiểm tầm xa.
- Nội tại: tăng giáp ảo theo % Quá tải.
- Chiêu 1: lơ lửng bằng động cơ, không bay.
- Chiêu 2: khiên giáp ảo scale ATK.
- Chiêu 3: phá trần 100% Quá tải, chùm lõi ngực, Quá Nhiệt độc
  nhất.
- Số cân bằng của bộ kỹ năng trên: CHƯA CHỐT, không suy ra thêm
  thông số ngoài phần đã chốt ở trên (chi tiết xem [skills.md](skills.md)).

## Nguồn đối chiếu

- Identity-lock/số đo/palette: `docs/animation/design-sheet-prep-5chars.md`
  mục 2–3 (kế thừa bài exam đã QA PASS, PR #233 comment 8079501280).
- Vai trò/quá tải/kỹ năng: [skills.md](skills.md), amendment Issue #259
  comment 8097830044, SHA-256
  `655d4f176ab9b2b7ca1d1109a3c5f6b62e654151579c64a34844c666a717659e`.
- Bộ kỹ năng chốt tối 26/12/2026 và laser đòn 4 bảo hiểm tầm xa:
  ASSIGN Issue #259 comment 8112035026 trên main
  8d0d61d24fbfcced780325d5c5c35f28ab732229 (file này đã tồn tại trên
  main, đợt này chỉ bổ sung mục kỹ năng, không ghi đè identity-lock).
- Chỉ nhân vật lấy cảm hứng từ series Elementals của chierit; thông số/cơ
  chế/cân bằng là của dự án (comment 8095507530). License/credit chi tiết
  của asset Rion: CHƯA CHỐT trong file này, xem CREDITS.md/ROSTER.md hiện
  hành, không tự suy ra điều kiện phát hành.

## Chưa chốt

- Số cân bằng (HP/ATK/tốc độ/cooldown/Quá tải gain-loss/scaling): CHƯA CHỐT.
- Animation file riêng, balance file riêng, assets-license file riêng:
  chưa tạo trong đợt này.
- Splash art/design sheet chính thức: chờ QA visual gate, chưa tuyên bố
  đạt chuẩn tại đây.
