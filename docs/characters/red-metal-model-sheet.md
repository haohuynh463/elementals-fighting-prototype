# Red Metal — model sheet plan + Attack01 motion-reference pilot

[Character/Content] Issue #141, event `content-red-metal-model-sheet-plan-20261225-1725`.
Checkpoint/DONE theo Lead RESUME `8064816021` (2026-12-25 18:34:25+07:00).
Không merge PR #200 khi chưa QA visual gate + Hào duyệt hướng.

## Nguồn motion reference (không phải video avatar thật)

- Công cụ sinh video không khả dụng ở khu vực tài khoản (BLOCKED `8063718140`);
  Lead thay bằng gói keyframe tĩnh, ghi rõ là motion reference thay thế,
  không tuyên bố đã dùng video avatar/Google Flow/Veo thật.
- Branch `lead/mech-avatar-source-20261224`, head
  `e86992a72101dacc94664daddde1e2e8a262da98`, thư mục
  `assets/red_metal/reference/small/` (7 file). Đọc/tải từng file một qua
  Composio, không đọc lại zip/base64 3 phần cũ.
- Kiểm chứng 2026-12-25: 7/7 file khớp size + SHA-256 Lead ghi trong
  RESUME `8064816021` (README 1.546 B `72209b1a…`, keyframe-01/05 121.038 B
  `8cbb2019…`, keyframe-02 102.658 B `e3e2c1f4…`, keyframe-03 104.791 B
  `55325555…`, keyframe-04 99.951 B `8b7e6a65…`, contact-sheet 126.894 B
  `fd487c1e…`). Heartbeat bằng chứng: `8064896709`.

## Số đo khóa canvas/root/baseline (canvas 640x360)

Đo trực tiếp trên 5 keyframe (loại hàng ground line khi tính bbox nhân vật):

| Keyframe | bbox nhân vật x | đỉnh đầu y | chân sau (bottom band) | chân trước |
| --- | --- | --- | --- | --- |
| 01 guard | 208–370 | 33 | 208–244 | 308–363 |
| 02 windup | 208–377 | 38 | 208–244 | 308–363 |
| 03 punch | 172–469 | 38 | 190–206 (mũi chân) | 308–363 |
| 04 retract | 208–371 | 33 | 208–244 | 308–363 |
| 05 guard | 208–370 | 33 | 208–244 | 308–363 |

- Ground line: hàng y=324–326 mọi keyframe; baseline khóa **y=324**.
- Chân trước **cố định tuyệt đối** (cụm x=308–363 giống hệt 5/5 keyframe):
  không foot-slide, không floating.
- Chân sau bám đất ở guard/windup/retract (208–244), khi punch pivot lên
  mũi chân (190–206) — đúng quy tắc AMENDMENT `8063590458`: đấm tại chỗ,
  chân sau được pivot, hông/eo/vai xoay, không tịnh tiến toàn thân.
- Root khóa **x=290** (giữa hai chân, dưới hông) cho onion-skin/preview.
- Đầu hạ 5px ở windup/punch (y 33→38): nén người khi ra đòn, không nhún
  cả thân xuống dưới baseline.

Bằng chứng hình: `assets/red_metal/reference/annotated-contact-sheet.png.b64`
(đánh dấu baseline đỏ, root xanh dương, chân trước xanh lá, chân sau cam)
và `assets/red_metal/reference/onion-guard-punch.png.b64` (onion guard+punch
cùng root/baseline). Hai file là bản .b64 theo quy ước archive hiện có của
PR #200; SHA-256 của PNG gốc ghi trong DONE trên Issue #141.

## Identity lock idle ↔ Attack01

- Một nhân vật duy nhất mọi pose: giáp đỏ/vàng, lõi ngực sáng, mặt nạ
  vàng/đỏ, vệt sáng xanh trên giáp; tỉ lệ đầu/thân/chân không đổi giữa
  guard và punch (chỉ tay đấm duỗi + thân xoay).
- Khi vẽ lại frame game: giữ nguyên identity-lock đã QA pass ở PR #200
  head `950eca7` (idle 6 + attack1 12), map nhịp theo keyframe:
  guard (idle) → windup (nén 5px, tay kéo sau) → punch (tay duỗi thẳng,
  chân sau pivot mũi chân, chân trước không đổi chỗ) → retract → guard.
- Cấm stretch/scale/flip/rotate/tween/warp frame cũ theo tiêu chí Lead
  2026-12-25: mỗi frame vẽ lại mới, bước chuyển nhỏ và mượt.

## Kế hoạch vẽ lại (sau khi Lead/QA duyệt pilot này)

1. Vẽ lại idle/Attack01 theo nhịp 5 keyframe trên, khóa root/baseline
   theo tỉ lệ canvas game hiện tại của PR #200, chân trước cố định.
2. Preview slow + contact-sheet đánh dấu chân/root như bản annotated ở đây;
   tự kiểm side-by-side idle↔attack1 cùng một nhân vật trước khi DONE.
3. Chỉ mở rộng sang action còn lại sau khi Hào duyệt hướng pilot;
   không merge PR #200 trước QA visual gate + duyệt đó.

## Giới hạn đã biết

- Pilot này là phân tích motion-reference + model-sheet plan + annotated
  preview; chưa có frame vẽ lại mới trong gói này và không dùng video thật.
- Keyframe nguồn là ảnh tĩnh 640x360 do Lead cấp; license/credit của ảnh
  nguồn chưa xác minh ngoài ghi nhận Lead-supplied trong README của gói.
