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


## Bản C — redo Attack01 strong cross theo reference v2 (RESUME 2026-12-25 20:43+07)

Lead REJECT DONE B `e39681b` (tay đấm yếu/khều, tư thế mềm) và stage reference v2 tại branch `lead/mech-avatar-source-20261224` commit `e9ee2bd09a3d61a01c8bb2f51e621188e14da989`, thư mục `assets/red_metal/reference/mixamo-small-v2/`. Nguồn CMU Graphics Lab Motion Capture Database subject 14 trial 02 (`14_02`, boxing), cửa sổ source frames 4880-5048, peak right cross frame 4952, elbow ~159 độ, reach 0.58 x body height. License/credit: CMU data free for research/commercial products, không resell data trực tiếp kể cả converted; credit bắt buộc "The data used in this project was obtained from mocap.cs.cmu.edu" (NSF EIA-0196217). Không stage raw BVH; mocap chỉ khung chuyển động/timing, redraw identity Red Metal, không trace tỉ lệ skeleton 1:1. Đã tải qua Composio README + keyframe-00/09/15/18/21/26/34/42, SHA-256 khớp README 8/8; `contact-sheet.png` (SHA README `89b0385a293522a8131ab539941ffc45ccc971fe942de1dec3a34221a788aae6`) và `punch-silhouette-slow.gif` (SHA README `ea48e2e21d4ba0b7ef97eead92372ee7976ff96b1ad79f06e57e254bb114bcc7`) bị Composio data_preview truncation nên chưa tải được bản đầy đủ (residual).

Bản C 7 frame vẽ lại mới `attack01_c_00..06.png.b64` (guard keyframe-00/09 -> load/coil keyframe-15 -> extension -> impact keyframe-18 -> hold keyframe-21 -> retract keyframe-26 -> guard/next combo keyframe-34/42), canvas 256x256 pivot (128,240) baseline y=240 chiều cao 200px hướng phải 12 FPS, không ghi đè pilot A `4d31bb4` hay bản B. Impact/hold (c_03/c_04): tay đấm duỗi thẳng ngang trục vai, fist_x 243/244, fist_y 79..88/79..89 (ngang vai/đầu), reach_from_hip 140.5/139.6px so với B impact fist_x 234 reach ~120px; xoay hông/eo -> ngực/vai -> tay, chuyển trọng lượng sang chân trước brace x131..169, chân sau duỗi dài pivot mũi chân x24..46 bám baseline y=240 (cả 7 frame bbox bottom y=240, chân sau không nhấc/ba lê), thân thẳng nghiêng tiến có kiểm soát torso_dx 16.6..29.3 (load/extension nghiêng theo lực, guard 16.6..17.9), tay còn lại giữ guard cằm, root/chân trước không trượt (front_foot_x ổn định 131..132..168..169), thu về guard nối Attack02. Cấm stretch/scale/flip/rotate/tween/warp frame cũ; đóng gói chỉ cắt pose/tách nền chroma/chuẩn hoá đồng nhất.

| file | bbox | front_foot_x | rear_foot_x | head_cx | hip_cx | torso_dx | torso_angle_deg | fist_x | fist_y | reach_from_hip | sha256 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| attack01_c_00.png | [62, 40, 173, 240] | 131..169 | 62..84 | 129.7 | 111.8 | 17.9 | 10.9 | 172 | 80..95 | 60.2 | `08f1c5a5912a71f01bd82434accd86468733d121ebcf26c647dce1ef6ff4d635` |
| attack01_c_01.png | [47, 40, 173, 240] | 131..169 | 51..66 | 131.4 | 102.1 | 29.3 | 17.5 | 172 | 88..99 | 69.9 | `d612f24475a906853f9a2058a56164d99ebad270262686238009b97ebb99b2fb` |
| attack01_c_02.png | [20, 40, 231, 240] | 132..169 | 21..39 | 128.9 | 103.7 | 25.2 | 15.2 | 230 | 78..88 | 126.3 | `16cfd0e28478c954feaa95ff412e086a4bae8f5e5b178f2cd9d4869fc99b7c19` |
| attack01_c_03.png | [28, 40, 244, 240] | 131..168 | 28..46 | 127.0 | 102.5 | 24.5 | 14.8 | 243 | 80..88 | 140.5 | `6558161cbac62eb2d18ab785efdd0c61462c459d92608bf9d911290470576a8e` |
| attack01_c_04.png | [24, 40, 245, 240] | 132..169 | 25..43 | 128.9 | 104.4 | 24.5 | 14.8 | 244 | 79..89 | 139.6 | `d2336915bb7b9b7b179b5dcb282acbb1c48916aa7670d02cd25f9721506688cc` |
| attack01_c_05.png | [40, 40, 189, 240] | 131..168 | 44..62 | 126.4 | 107.6 | 18.8 | 11.4 | 188 | 88..98 | 80.4 | `2e71e0901a345df545e5a0fe3977fbf3a4e6932d9a112a94b083ffc2339e9dfd` |
| attack01_c_06.png | [62, 40, 174, 240] | 131..169 | 62..84 | 128.8 | 112.2 | 16.6 | 10.1 | 173 | 79..91 | 60.8 | `4e4af095e7fb8c3b0a1a7cb3b19ceadfa109b2bf1eb53dec49fa9705c2c8d943` |

Bằng chứng C: `abc-side-by-side.png.b64` (SHA-256 `e02f604231b948cbd0deb5794100cae05f1d245a6ccf3a6bd07c4c438e209d6d`, A pilot / B v1 yếu / C v2 strong cùng baseline), `contact-sheet-c-marked.png.b64` (SHA-256 `7303310966ddf780e1798aa53e4bba7ca8b01d89438673a116f7e4c8fbd63316`, baseline/pivot root/chân trước/chân sau/trục thân/trục tay đấm từng frame), `preview-c-normal.gif.b64` (SHA-256 `c3d8d8c5cedd27c460c4c2b6694890662ab56cd41711392ac2f5f4868ebb7692`, 12 FPS), `preview-c-slow-0.25x.gif.b64` (SHA-256 `60dadd4aa5f4bfa87fd78dc88da1ac0ac6851fc88d890b8ae47038a7a31e46f8`, 0.25x), `preview-abc-slow-0.25x.gif.b64` (SHA-256 `672be4be12939f1519ab6f4ab136c6cbf6a9c00e18b6e6ec621a86b543d18aaa`, A/B/C chậm đồng bộ). Residual: chưa preview game thật cho bộ C 256x256; contact-sheet/GIF reference v2 chưa tải đầy đủ do truncation; chi tiết pixel giữa frame kề còn nhiễu vẽ tay. QA visual gate exact-head sau DONE (punch-force/arm-extension, torso-control, rear-foot-grounded-pivot, weight-transfer, hip-shoulder-rotation), không tự verdict/merge, chỉ sau QA PASS visual + Hào duyệt hướng mới đi tiếp.

## Bản C sửa guard arm C2-C6 (AMENDMENT 2026-12-25 21:04+07)

Hào xem preview C chậm 0.25x lúc 21:03+07 và chỉ lỗi tay còn lại đưa ngang qua ngực; QA visual gate FAIL exact-head `4b18fc96e67f4bb42febd3f851ce90bf153bc1c5` (Lead ACCEPT + PING 8068342545). Event `content-red-metal-attack01-c-guard-arm-fix-20261225-2105`, work_key `content:red-metal:attack01-c:guard-arm-crossing-fix:4b18fc9`, CLAIM 8068556029 kèm LATE_PICKUP_REPORT (pickup 797s, hook c=15137).

Sửa đúng frame C2-C6 (`attack01_c_02..06.png.b64` ghi đè bản C cũ; C00/C01 giữ nguyên): vẽ lại mới guard arm theo onion-skin pose C — bắp tay buông sát sườn, khuỷu ép sát thân, cẳng tay thủ gập DỌC trước ngực/mặt, nắm đấm thủ sát cằm/má; không còn cẳng tay nằm ngang/chéo xuyên ngực, không đoạn tay thừa/tay thứ ba. Giữ punch arm duỗi thẳng trục vai (impact/hold fist_x 243/244, reach_from_hip 140.5/139.4), torso-control (torso_dx C2-C6 25.0/24.5/24.3/20.0/16.3), rear-foot grounded pivot (chân sau C2 20..39, C3 28..47, C4 24..41, C5 44..62, C6 62..84; bbox bottom y=240 cả 5 frame), weight-transfer/hip-shoulder rotation, root/baseline/pivot (canvas 256x256, pivot (128,240), baseline y=240, cao 200px, chân trước 131..132..168..169 không trượt), identity Red Metal. Cấm stretch/scale/flip/rotate/tween/warp frame cũ; đóng gói chỉ cắt pose/tách nền chroma/chuẩn hoá đồng nhất. C05 thu tay về guard sát cằm (fist_x 170) thay vì nửa tầm, nối C06 guard.

| file | bbox | front_foot_x | rear_foot_x | head_cx | hip_cx | torso_dx | torso_angle_deg | fist_x | fist_y | reach_from_hip | sha256 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| attack01_c_02.png | [20, 40, 232, 240] | 132..169 | 20..39 | 128.8 | 103.8 | 25.0 | 15.0 | 231 | 88..88 | 127.2 | `7aa4d7a7881f8dad49620bde1a7ea2ded1390faadcca9307d72632b1bb21b0b6` |
| attack01_c_03.png | [28, 40, 244, 240] | 131..168 | 28..47 | 127.0 | 102.5 | 24.5 | 14.8 | 243 | 80..88 | 140.5 | `35f99ee1859f86453cc8f5e10696bcae5b64ba15bac19adab5de19d2d9c42294` |
| attack01_c_04.png | [24, 40, 245, 240] | 132..169 | 24..41 | 128.9 | 104.6 | 24.3 | 14.6 | 244 | 79..89 | 139.4 | `214798dc0d68a7887305fefa55625a314cb85042253a616595ebedb702aa4c93` |
| attack01_c_05.png | [40, 40, 171, 240] | 131..168 | 44..62 | 127.6 | 107.6 | 20.0 | 12.1 | 170 | 75..88 | 62.4 | `10d7cc6335b4937fc40f7d135d9148e59cd95b7c19767a8c6d6a0739e5ae877b` |
| attack01_c_06.png | [62, 40, 174, 240] | 131..169 | 62..84 | 128.6 | 112.3 | 16.3 | 9.9 | 173 | 80..92 | 60.7 | `531b5b7a82d860193869aeb4395bb496daf9dedd65bb92d88a024242d5b7e8ce` |

Bằng chứng sửa guard: `guard-before-after-c2-c6.png.b64` (SHA-256 `5585822ec5476ac2537646cb4307700749f3db1a25a83dec1a562d91595af8c2`, hàng trên C2-C6 trước/sửa crossing, hàng dưới sau/guard dọc), `contact-sheet-c-guard-marked.png.b64` (SHA-256 `750ae7bb188c46ed324225ec1807e7ff5d8b4929055057ff929b4d599b69c344`, baseline/pivot root/chân trước/chân sau/trục thân/trục tay đấm + khung guard vertical C2-C6), `preview-c-guard-normal.gif.b64` (SHA-256 `9bbb530dca456eaa70d23d3a61e2a1ab7353f76736e3b56fa98b1555a5a62ab2`, 12 FPS), `preview-c-guard-slow-0.25x.gif.b64` (SHA-256 `36c4d3d16b0eda7b753034b9afd5bd02edd8fcbdba5056f002b515e00a9e47b6`, 0.25x). Residual: chưa preview game thật bộ C 256x256; chi tiết pixel frame kề còn nhiễu vẽ tay. QA visual gate bản sửa phải có guard-arm-crossing PASS/FAIL riêng cùng punch-force/arm-extension, torso-control, rear-foot-grounded-pivot, weight-transfer, hip-shoulder-rotation; không tự verdict/merge PR #200, chỉ sau QA PASS visual + Hào duyệt hướng mới đi tiếp.

## Bản C sửa three-arm C2-C4, rà C0-C6 (REJECT/AMENDMENT 2026-12-25 21:47+07)

Hào xem preview chậm bản sửa guard lúc 21:47+07 và chỉ rõ xuất hiện 3 tay; Lead REJECT PR #200 exact-head `5423ced967374e9b8a33ce6780bdb276419be997` (frames C2-C4 đọc thành 3 tay/3 nắm/đoạn thừa), event `content-red-metal-attack01-three-arm-fix-20261225-2147`, work_key `content:red-metal:attack01:three-arm-fix:5423ced`, CLAIM 8069123147 kèm LATE_PICKUP_REPORT. Không merge PR #200.

Sửa đúng C2-C4 (`attack01_c_02..04.png.b64` ghi đè; C00/C01/C05/C06 giữ nguyên sau khi rà crop thân trên): vẽ lại mới vùng tay thủ/giáp vai sau theo onion-skin pose C — bỏ hẳn cẳng tay chéo xuyên thân và đoạn vàng buông dưới giáp vai sau; tay thủ là một chuỗi liên tục duy nhất vai (giáp vai sau) -> khuỷu ép sát sườn -> cổ tay -> nắm đấm sát cằm, cẳng tay dựng dọc trước ngực; tay đấm duỗi thẳng trục vai. Mỗi frame C0-C6 chỉ đúng 2 vai/2 khuỷu/2 cổ tay/2 nắm đấm (bảng đếm + overlay skeleton 2 tay bên dưới), không đoạn tay/nắm thừa, không tay thứ ba do giáp/mảng màu/đường viền. Giữ punch-force (C02 fist_x 231 reach 127.2; impact C03 fist_x 243 fist_y 80..88 reach 140.5; hold C04 fist_x 244 fist_y 79..89 reach 139.4), torso-control (torso_dx C2-C4 25.0/24.6/24.3), rear-foot grounded pivot (chân sau C2 20..39, C3 28..47, C4 24..41; bbox bottom y=240), weight-transfer/hip-shoulder rotation, root/baseline/pivot (canvas 256x256, pivot (128,240), baseline y=240, cao 200px, chân trước 131..132..168..169), identity Red Metal. Cấm stretch/scale/flip/rotate/tween/warp frame cũ; đóng gói chỉ cắt pose/tách nền chroma/chuẩn hoá đồng nhất.

| file | bbox | front_foot_x | rear_foot_x | torso_dx | fist_x | reach_from_hip | sha256 |
|---|---|---|---|---|---|---|---|
| attack01_c_02.png | [20, 40, 232, 240] | 132..169 | 20..39 | 25.0 | 231 | 127.2 | `1ddc0051ac8bd0603dca43b67e6a18d4b3a1ba407e008747ab5f74cecd19e707` |
| attack01_c_03.png | [28, 40, 244, 240] | 131..168 | 28..47 | 24.6 | 243 | 140.5 | `a65628c0adcaac42681eb709dd60d845cc1eea5a7d1ad0f59c91242825f200b0` |
| attack01_c_04.png | [24, 40, 245, 240] | 132..169 | 24..41 | 24.3 | 244 | 139.4 | `76699d070661da1ef953eeb64c4758fa9eea1a550ef5543daad465a6d902d67b` |

Bảng đếm giải phẫu từng frame (A = tay thủ/giáp vai sau, B = tay lead/đấm; tọa độ S vai/E khuỷu/W cổ tay/F nắm trên canvas 256x256, khớp `overlay-skeleton-2arm-c0-c6.png.b64`):

| frame | vai | khuỷu | cổ tay | nắm đấm | chuỗi A (S-E-W-F) | chuỗi B (S-E-W-F) |
|---|---|---|---|---|---|---|
| C00 | 2 | 2 | 2 | 2 | (92,90)-(96,120)-(122,108)-(134,92) | (130,84)-(150,124)-(154,104)-(158,86) |
| C01 | 2 | 2 | 2 | 2 | (104,88)-(112,124)-(136,112)-(150,94) | (132,84)-(144,116)-(154,104)-(160,92) |
| C02 | 2 | 2 | 2 | 2 | (88,92)-(96,132)-(122,104)-(130,88) | (142,84)-(176,84)-(208,84)-(224,84) |
| C03 | 2 | 2 | 2 | 2 | (92,92)-(100,132)-(126,104)-(134,88) | (146,82)-(182,82)-(214,82)-(236,84) |
| C04 | 2 | 2 | 2 | 2 | (92,92)-(100,132)-(126,104)-(134,88) | (146,82)-(184,82)-(216,82)-(237,84) |
| C05 | 2 | 2 | 2 | 2 | (92,92)-(98,128)-(118,106)-(128,92) | (136,84)-(154,122)-(156,104)-(160,86) |
| C06 | 2 | 2 | 2 | 2 | (94,92)-(100,128)-(120,106)-(130,92) | (138,84)-(156,122)-(158,104)-(162,86) |

Bằng chứng sửa three-arm: `three-arm-before-after-c2-c4.png.b64` (SHA-256 `867de0afe27251d4e06162e24e9a436f46781e27e1575dd666708305e95bc6e4`, trên C2-C4 trước/đọc 3 tay 5423ced, dưới sau/đúng 2 tay), `contact-sheet-c-2arm.png.b64` (SHA-256 `ea5a6499f2f54320010cd9f8cf43619774af33de402139157869fbc900858574`, C0-C6 baseline/pivot/chân/trục thân), `upper-crop-c0-c6-2arm.png.b64` (SHA-256 `eda29bb0f02c6835ecaad7c0e3a3b01c0f38fed8b1a11666de73d489df82d51d`, crop thân trên từng frame C0-C6), `overlay-skeleton-2arm-c0-c6.png.b64` (SHA-256 `ce1a935128514b7eb03f1e8ce8e9279ea80cf551cf0d796b78d9908b37599e77`, skeleton đúng 2 tay S/E/W/F từng frame), `preview-c-2arm-normal.gif.b64` (SHA-256 `5220787c6fe2ff7bcffd2bfe1ce8165f8a080f1bc470214d929fd70685c89097`, 12 FPS), `preview-c-2arm-slow-0.25x.gif.b64` (SHA-256 `58d3bc0ed4d9c366afd97f9363e4296c3dd8db0a9817096b46db1b3348b0f25a`, 0.25x). Residual: chưa preview game thật bộ C 256x256; chi tiết pixel frame kề còn nhiễu vẽ tay; C00/C01/C05/C06 không vẽ lại (rà crop thấy 2 nắm/2 chuỗi, QA đếm độc lập). QA visual gate exact-head mới bắt buộc acceptance_map có arm-count-anatomy đếm riêng vai-khuỷu-cổ tay-nắm từng frame C0-C6 đối chiếu overlay; bất kỳ frame nào đọc 3 tay/3 nắm/đoạn thừa là FAIL, không waive; không tự verdict/merge PR #200, chỉ sau QA PASS visual + Hào duyệt hướng mới đi tiếp.
