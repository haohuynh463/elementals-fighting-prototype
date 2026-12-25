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


## Pilot frame Idle + Attack01 vẽ lại thật (event `content-red-metal-pilot-frames-20261225-1849`)

Sau QA PASS visual gói model-sheet exact-head `c639b610` (comment
`8065303701`) và Lead ACCEPT/PING `8065371769`, Character/Content vẽ mới
Idle 8 frame + Attack01 7 frame theo motion reference/model-sheet trên:
mỗi pose vẽ mới trên sheet pose (onion-skin theo nhịp guard → windup →
đấm nửa chừng → đấm hết tầm → giữ → thu → guard), không
stretch/scale/flip/rotate/tween/warp frame cũ thành frame mới. Pose
windup ở sheet chính bị nhấc chân đã bị loại và vẽ lại pose bổ sung
windup + đấm nửa chừng cùng identity. Đóng gói chỉ gồm cắt từng pose,
tách nền chroma, chuẩn hóa đồng nhất về canvas **256x256**, pivot
**(128,240)**, baseline **y=240** mọi frame, chiều cao nhân vật 200px,
hướng phải (dùng `flip_h` khi quay trái), 12 FPS, PNG RGBA nền trong
suốt lưu dạng `.png.b64` theo quy ước PR #200 tại
`assets/red_metal/pilot/`.

- Chân trước cố định: cụm x=132–134..170–172 ở 15/15 frame (không
  foot-slide/floating); chân sau bám đất ở guard, pivot mũi chân khi
  đấm (cụm thu hẹp, ví dụ attack01_04 x=36–44).
- Preview chậm 0.25x: `assets/red_metal/pilot/preview-slow-0.25x.gif.b64`
  (GIF SHA-256 `d63bd638052180da74c93b3bac013444b3853f57b7d0ae77c98ee950d7ff4cbe`);
  contact sheet đánh dấu root/baseline/chân:
  `contact-sheet-marked.png.b64` (SHA-256
  `7d870558809f42c87f0f6230a18602499cd998b9d507f763270a3439ef07f5f5`);
  side-by-side mẫu gốc/idle/Attack01: `side-by-side-identity.png.b64`
  (SHA-256 `c0698b1a3e53cb50c600264ff6a8d6f92115effa157e26e5eaf3675e47789db4`).
- Chưa có preview trong game thật cho bộ pilot 256x256 này (chưa nối
  vào gameplay code theo phạm vi ASSIGN `8065155143`); license/credit
  ảnh reference nguồn vẫn chưa xác minh ngoài ghi nhận Lead-supplied.
  Không merge PR #200 trước QA visual gate frame mới + Hào duyệt hướng.

| Frame | bbox | chân trước x | chân sau x | SHA-256 PNG |
| --- | --- | --- | --- | --- |
| idle_00.png | [65, 40, 176, 240] | [134, 170] | [65, 89] | `1b1a0213cca703cc…` |
| idle_01.png | [66, 40, 177, 240] | [134, 170] | [66, 89] | `fcfcadb1a1bdad6d…` |
| idle_02.png | [64, 40, 176, 240] | [133, 170] | [64, 87] | `78f37f09f464e567…` |
| idle_03.png | [66, 40, 177, 240] | [134, 171] | [66, 89] | `d295d4e0ba467d07…` |
| idle_04.png | [65, 40, 176, 240] | [134, 170] | [65, 89] | `bb21cf4203f46a1c…` |
| idle_05.png | [65, 40, 176, 240] | [134, 170] | [65, 89] | `00ea2485ed6f41cc…` |
| idle_06.png | [58, 40, 182, 240] | [132, 171] | [58, 84] | `d997d2a8b9075fcf…` |
| idle_07.png | [66, 40, 177, 240] | [134, 171] | [66, 89] | `d1420da35f780813…` |
| attack01_00.png | [64, 40, 176, 240] | [133, 170] | [64, 88] | `1801ef3a93b7dd7d…` |
| attack01_01.png | [38, 40, 183, 240] | [132, 171] | [43, 59] | `6e4ca70541dde0df…` |
| attack01_02.png | [42, 40, 230, 240] | [133, 172] | [46, 59] | `266f9a77aad455d8…` |
| attack01_03.png | [43, 40, 237, 240] | [133, 171] | [50, 66] | `a4d1309d824ebfb0…` |
| attack01_04.png | [31, 40, 250, 240] | [133, 171] | [36, 44] | `079f33883102a45d…` |
| attack01_05.png | [43, 40, 202, 240] | [133, 171] | [49, 67] | `aed8912f87fe6b03…` |
| attack01_06.png | [64, 40, 177, 240] | [134, 171] | [64, 88] | `8070a6411f964837…` |
