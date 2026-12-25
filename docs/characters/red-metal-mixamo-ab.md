# Red Metal — Mixamo/mocap A/B Attack01 (bản B)

- Event: `content-red-metal-mixamo-ab-attack01-20261225-1929` (Issue #141, ASSIGN 8066120885, AMENDMENT 8066196137).
- A = pilot Attack01 hiện tại trên PR #200 head `4d31bb476f6c9ae294a355e078b2b5265a3a03c9` (giữ nguyên, không ghi đè). Hào bác A lúc 19:30+07 2026-12-25: thân cúi gập, chân sau đưa ra sau như múa ba lê.
- B = `assets/red_metal/pilot_mixamo_ab/attack01_b_00..06.png.b64`, 7 frame vẽ lại mới theo motion reference, sửa đúng hai lỗi trên. Chưa tuyên bố đạt trước QA visual gate exact-head + Hào duyệt hướng; không merge PR #200 trong event này.
- Idle: `idle_06` giữ nguyên ở A, không sửa idle trong event này.

## Nguồn motion / license / credit

- Reference Lead stage: branch `lead/mech-avatar-source-20261224` head `6d184aa98f4e8bed0977a3da8a7e6ed3f93b17ab`, thư mục `assets/red_metal/reference/mixamo-small/` (README + contact-sheet + keyframe-00/07/14/16/24 đã tải qua Composio, SHA-256 khớp README 6/6).
- Skeleton: CMU Graphics Lab Motion Capture Database clip 143_23 (punching/kicking), peak source frame 312, side projection khóa ground/root/feet. Credit: "The data used in this project was obtained from mocap.cs.cmu.edu" (NSF EIA-0196217). CMU terms theo README reference: data free for research/commercial products; không resell data trực tiếp kể cả đã convert. Đây chỉ là khung chuyển động/timing, không đồ tỉ lệ skeleton 1:1, không đưa file reference gốc vào thư mục B.
- Mixamo chính thức cần Adobe ID để tải; không tạo tài khoản giả, không chi tiền. Hadukis free Mixamo-compatible pack (https://hadukis.itch.io/survival-animation-pack-free) cấm resell/redistribute file nên không tải/đưa file Hadukis vào repo; idle/walk của pack đó từ 100STYLE CC BY 4.0 (ghi nhận theo README reference, chưa dùng trực tiếp trong bản B).

## Phương pháp + tiêu chí tư thế bản B

- Vẽ lại mới 7 pose Attack01 (guard -> windup -> đấm nửa -> đấm hết tầm -> giữ -> thu nửa -> guard) theo timing skeleton reference + onion-skin pose trước, giữ identity Red Metal cao thon (giáp đỏ/vàng, lõi ngực xanh, mắt xanh). Cấm stretch/scale/flip/rotate/tween/warp frame cũ; đóng gói chỉ cắt pose, tách nền chroma, chuẩn hoá đồng nhất canvas 256x256, pivot (128,240), baseline y=240, chiều cao nhân vật 200px, hướng phải, 12 FPS.
- Thân thẳng có kiểm soát: cột sống/ngực/đầu giữ trục chiến đấu ổn định, chỉ nghiêng tiến nhẹ theo lực đấm; không cúi gập hông, không sụp đầu/chest, không đổi trục thân đột ngột.
- Chân sau bám đất: bàn chân sau phẳng trên baseline, gối khuỵu, không nhấc/duỗi thẳng/chĩa mũi kiểu ba lê; chân trước phẳng bám đất, trọng lượng dồn sang chân trước khi đấm; xoay hông/eo trước, ngực/vai theo sau, tay đấm duỗi theo trục vai, tay còn lại thủ cằm; thu về guard thân vẫn thẳng.

## Đo đạc từng frame B

Cột torso: head_cx = trọng tâm alpha dải y42..72, hip_cx = trọng tâm alpha dải y138..158, torso_dx = head_cx - hip_cx, góc trục thân so với phương đứng. torso_dx ổn định 16.0..17.1px (góc 9.8..10.4 độ) suốt chuỗi: nghiêng tiến nhẹ không đổi, không có frame nào gập/sụp trục đột ngột. Chân trước cụm x133..134..169..170 và chân sau x64..65..86..88 ở cả 7 frame, bbox bottom y=240 tất cả: hai chân phẳng bám baseline, không foot-slide, chân sau không rời đất.

| file | bbox | front_foot_x | rear_foot_x | head_cx | hip_cx | torso_dx | torso_angle_deg | sha256 |
|---|---|---|---|---|---|---|---|---|
| attack01_b_00.png | [65, 40, 175, 240] | 134..170 | 65..88 | 131.5 | 114.6 | 16.9 | 10.3 | `3ab4a71ea01d81bb0c29ee72b4359a639a961db1685facc9e2b0b37ce6c22cda` |
| attack01_b_01.png | [60, 40, 176, 240] | 133..170 | 65..87 | 132.3 | 115.2 | 17.1 | 10.4 | `03b10076464b09ef119a21902f3d6f5751fdfc021068daaeaddc47bc5b720dba` |
| attack01_b_02.png | [65, 40, 227, 240] | 134..170 | 65..88 | 131.5 | 114.8 | 16.7 | 10.2 | `7a5b71f683a9323aea3a757c0d28f72a5c6b90a26b9aa677d091d5d0a4851ab3` |
| attack01_b_03.png | [64, 40, 235, 240] | 134..169 | 64..86 | 130.9 | 114.1 | 16.8 | 10.2 | `8623e4fb7411edf441f35d33a26f1c65711c79697678d17bf506cfb410fccd72` |
| attack01_b_04.png | [64, 40, 234, 240] | 134..169 | 64..87 | 130.2 | 114.2 | 16.0 | 9.8 | `5f2f694a9cc989691b25957e3f0de08dbf5998e5ca7da9ce70e0a34f2065ef49` |
| attack01_b_05.png | [64, 40, 205, 240] | 134..169 | 64..87 | 130.3 | 113.8 | 16.5 | 10.1 | `af1defc44cfdf876a39d8aca3704c17d90df9354096cef21c81ea0580d572857` |
| attack01_b_06.png | [65, 40, 176, 240] | 134..170 | 65..87 | 131.3 | 114.6 | 16.7 | 10.2 | `17bfbda17cdd33726f19972bcce37a80407105aa5b38b64f29c9ac63a51c3244` |

## Bằng chứng A/B + preview

- `ab-side-by-side.png.b64` (SHA-256 `b587f2580102b543ceb29ae33f7be65e8dccd220d5c4f0e830c82aaadf70b20f`): hàng trên A pilot attack01_00..06, hàng dưới B attack01_b_00..06, cùng baseline.
- `contact-sheet-b-marked.png.b64` (SHA-256 `10b7a71618d3337fae14e0b66b20f3576c650cf0d4a39aea3e28c3a215608ca2`): đánh dấu baseline đỏ y=240, pivot/root (128,240) vàng, trục pivot x=128 xanh dương, chân trước xanh lá, chân sau cam, trục thân hồng hip->head từng frame.
- `preview-b-normal.gif.b64` (SHA-256 `20e2398e2a3162c22222f4e1c107b981ef2cf3708e7fcf06ff7e59a0c34c2939`): B tốc độ thường 12 FPS.
- `preview-b-slow-0.25x.gif.b64` (SHA-256 `6db85b1b8f15404a9cdea5eb8c735eaf6787002f78e0459cf60877593731d13c`): B chậm 0.25x (3 FPS) để QA kiểm pivot chân sau + trục thân.
- `preview-ab-slow-0.25x.gif.b64` (SHA-256 `175d0b3b9bbbe8a30be011ea42fde597b497b6e7d017565af3d70236e56fc7ae`): A trên / B dưới chạy chậm đồng bộ.

## Giới hạn còn lại

- Chưa có preview trong game thật cho bộ B 256x256 (event này không nối gameplay code, không sửa gameplay).
- Frame vẽ lại mới từng pose nên chi tiết pixel giữa frame kề nhau còn nhiễu vẽ tay; QA visual gate exact-head + Hào duyệt hướng quyết định đạt/không, đặc biệt hai tiêu chí torso-control và rear-foot-grounded-pivot.
- Không redo combo/Skill/Ultimate, không tự verdict, không merge PR #200.
