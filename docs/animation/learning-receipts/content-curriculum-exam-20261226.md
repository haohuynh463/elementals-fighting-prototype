# Bài nộp kiểm tra curriculum animation/character-design/splash-art v1.1.1 — Character/Content

- event_id: `content-curriculum-exam-20261226-0626`
- work_key: `content:learning:animation-curriculum-v111-exam:v1`
- Issue: #141; ASSIGN 8078993302 (2026-12-26T06:26:07+07:00); CLAIM 8079161616
- Tài liệu đã đọc: `docs/animation/animation-curriculum.md` từ Git `main`
  `c774e139c9aabf6caf13eb067b16766c920bfe04`, doc_version `1.1.1`,
  doc_sha256 `e5a7f85374cb26cf24a59c146c71a4e22e056efe69084bc35acd5780c5472124`
  khớp registry `docs/animation/animation-curriculum-gate.json` trên cùng main
  (blob curriculum `52f5c962bfa5ab1a6fd1aa9d4a91e90565857742`).
- Phạm vi nộp: receipt + bài tập/bài kiểm tra viết của 12/12 chương trong 2 file
  `content-curriculum-exam-20261226.json` + `.md` này. Chưa vẽ design
  sheet/splash art/idle chính thức; các số đo/bố cục dưới đây là bài làm trên
  giấy để QA chấm từng chương trước khi mở phase vẽ. Không tự verdict:
  `qa_verdict` từng chương và `qa_overall` để `pending` chờ QA độc lập.
- Mẫu identity chuẩn áp dụng xuyên suốt: Rion "Lõi Đỏ" (cao thon, mặt nạ vàng
  dài, mắt/lõi/mạch/đèn xanh, giáp đỏ sẫm, mảng vàng ngực trên/bắp tay/cẳng
  tay/gối), Kael "Kiếm Lửa", Selene "Người Giữ Sách Cấm", Raka "Kẻ Rình Gió"
  (lùn/khom), Doro "Núi Đá". Hệ quy chiếu chung: canvas 256x256, pivot
  (128,240), baseline y=240; trục x tăng sang phải (hướng mặt/đòn), y tăng xuống.

## Bảng tỉ lệ identity dùng cho mọi chương (số đo kế hoạch, px)

| Nhân vật | Cao đỉnh đầu→baseline | Rộng vai | Rộng hông | Dài chân hông→baseline | Đầu | Dấu hiệu bất đối xứng / khóa |
|---|---|---|---|---|---|---|
| Rion Lõi Đỏ | 208 (y32) | 52 | 36 | 104 | 26 | Lõi kim cương xanh giữa mảng vàng ngực; đèn xanh lòng bàn tay; cao thon — đậm người/chân ngắn là FAIL |
| Kael Kiếm Lửa | 200 (y40) | 56 | 38 | 98 | 27 | Kiếm lửa cầm tay phải của nhân vật; vệt lửa không che nắm/vũ khí |
| Selene Người Giữ Sách Cấm | 196 (y44) | 48 | 40 | 94 | 27 | Sách cấm ôm tay trái của nhân vật; tay phải rảnh để thi triển |
| Raka Kẻ Rình Gió | 148 (đỉnh lưng y92, đầu y104) | 54 (khom) | 42 | 62 | 30 | Lùn + khom: trục thân nghiêng ~28° về trước, gối luôn gập; đứng thẳng cao bằng Rion là FAIL identity |
| Doro Núi Đá | 204 (y36) | 78 | 58 | 88 | 30 | Khối đá vai/hông rộng có chủ đích; rộng của Doro không áp cho Rion |

Đếm khớp chuẩn mọi nhân vật/mọi pose: 2 vai, 2 khuỷu, 2 cổ tay, 2 nắm,
2 hông, 2 gối, 2 cổ chân, 2 bàn chân. Bất kỳ đoạn/mảng nào đọc thành tay/chân
thứ ba đều FAIL chương 1/2/10 bất kể màu đẹp.

## Chương 1 `anatomy-proportions-joints` — Giải phẫu, tỉ lệ, khớp

Bài tập (overlay skeleton 6 pose của Rion, root (128,240), baseline y=240;
tọa độ khớp chính, tay trước = tay đấm/thủ gần camera):

| Pose | Vai trước/sau | Khuỷu trước/sau | Cổ tay/nắm trước | Nắm sau | Hông trước/sau | Gối trước/sau | Bàn chân trước/sau |
|---|---|---|---|---|---|---|---|
| idle | (142,86)/(116,88) | (150,118)/(108,120) | (146,148) | (112,150) | (140,140)/(118,140) | (146,190)/(114,190) | (152,240)/(106,240) |
| guard | (144,84)/(118,88) | (138,116)/(112,122) | (140,92) gần cằm (134,70) | (124,104) gần cằm | (142,140)/(118,140) | (150,190)/(112,192) | (156,240)/(104,240) |
| windup | (136,86)/(124,84) | (122,112)/(110,118) | (118,96) kéo sau | (116,120) | (138,140)/(120,138) | (148,190)/(112,190) | (154,240)/(102,240) pivot gót |
| cross_peak | (150,82)/(112,90) | (178,80)/(106,118) | (206,78) ngang vai/đầu, trục vai→nắm thẳng | (120,100) thủ dọc gần cằm | (146,138)/(114,142) | (154,188)/(110,192) | (160,240)/(100,240) |
| retract | (146,84)/(116,88) | (162,96)/(108,120) | (172,92) trên đường về | (122,102) | (144,140)/(116,140) | (152,190)/(112,190) | (158,240)/(102,240) |
| thruster_landing | (140,92)/(118,96) | (148,124)/(110,128) | (144,152) | (114,154) | (140,150)/(118,150) nén | (152,196)/(108,196) gập nén | (158,240)/(100,240) phẳng bám đất |

Kiểm tra: cả 6 pose đếm đủ 2/2/2/2 tay + 2/2/2/2 chân theo bảng; tay thủ
cẳng tay dựng dọc (khuỷu dưới nắm, sát sườn), cấm cẳng tay ngang xuyên ngực;
tay đấm cross_peak thẳng trục vai (150,82)→(206,78); chân bám baseline, chân
sau pivot mũi/gót không ba lê; trục vai xoay ngược trục hông ở windup→cross.
Áp dụng 5 nhân vật: Raka giữ cùng đếm khớp nhưng mọi tọa độ vai/hông thấp hơn
~55px và trục thân nghiêng 28° (khom là identity, không phải lỗi cúi gập của
Rion); Doro vai rộng 78 nhưng chuỗi khớp vẫn 2 tay — mảng đá vai không được
buông thành đoạn thứ ba; Selene tay trái ôm sách: khuỷu trái gập sát sườn,
sách nằm trong khoảng tay–thân, không thay thế cẳng tay; Kael tay phải cầm
kiếm: cổ tay–nắm–chuôi thẳng trục, lưỡi kiếm không tính là đoạn tay.
Tự kiểm: pass theo tiêu chí chương (đủ 6 pose, đếm đúng, thủ dọc, đấm trục
vai, baseline khóa, Rion cao thon). Lỗi mẫu phải tránh: đoạn vàng dưới giáp
vai sau đọc thành tay thứ ba — xử lý bằng tách mảng vàng khỏi chuỗi tay sau
và giữ khoảng âm tay–thân (chương 2).

## Chương 2 `pose-silhouette-line-of-action` — Pose, silhouette, đường hành động

Bài tập: 6 pose chương 1 tô đen, thu 25% (64x64), động từ: idle "đứng thở",
guard "thủ chờ", windup "nén kéo", cross_peak "đấm xuyên", retract "rút về",
thruster_landing "tiếp đất nén". Line of action: idle/guard S-curve nhẹ
đầu–thân–chân trụ; windup C-curve ngửa sau; cross_peak đường chéo thẳng
gót sau→hông→vai→nắm; landing C-curve nén xuống.
Kiểm tra: chỉ nhìn silhouette gọi đúng 6 động từ trên; khoảng âm bắt buộc:
giữa cẳng tay thủ và ngực (guard), giữa hai chân (mọi pose), dưới tay đấm và
trên hông (cross_peak). Đếm trên silhouette: 2 tay/2 chân từng pose.
Áp dụng: Raka silhouette thấp/khom đọc "rình" ngay ở thumbnail — nếu Raka
đứng thẳng silhouette trùng Rion là FAIL; Doro silhouette khối rộng "núi"
nhưng đầu vẫn tách khỏi vai bằng khoảng âm cổ; Selene sách tạo khối chữ nhật
trước bụng — phải tách khỏi cẳng tay bằng khoảng âm, không dính thành cục;
Kael lưỡi kiếm là đường chéo phụ, silhouette vẫn đếm 2 tay.
Tự kiểm: pass (một ý/pose, khoảng âm rõ, một đường hành động).

## Chương 3 `weight-center-inertia` — Trọng lượng, trọng tâm, quán tính

Bài tập/kiểm tra (Rion, đế chân = khoảng x hai bàn chân, trọng tâm COM):

| Pose | Đế chân x | COM x | Chân chịu lực | Nhận xét cân bằng/brace |
|---|---|---|---|---|
| idle | 106–152 | 128 | đều hai chân | COM giữa đế, ổn định |
| guard | 104–156 | 130 | chân trước 60% | sẵn sàng tiến, COM trong đế |
| windup | 102–154 | 120 | chân sau 70% | dồn sau lấy đà, COM trong đế |
| cross_peak | 100–160 | 142 | chân trước brace, chân sau pivot | COM tiến về mép trước nhưng còn trong đế nhờ chân trước brace; hông chuyển +12px so windup |
| retract | 102–158 | 132 | chuyển dần về đều | quán tính thân dừng sau nắm |
| thruster_landing | 100–158 | 128 | hai chân nén | COM hạ 10px (nén gối/hông) rồi hồi, root không trượt |

Root khóa (128,240) khi chân đứng yên; chỉ COM/hông dịch. Áp dụng: Doro COM
thấp hơn (khối hông/chân nặng) và dịch ít hơn khi đấm — quán tính lớn, recovery
chậm hơn Rion; Raka COM luôn thấp/gần đất, lao nhanh nhưng brace bằng chân
trước gập sâu; Selene sách nặng tay trái kéo COM lệch trái 4px, hông bù phải;
Kael vung kiếm: COM dịch theo vòng kiếm nhưng chân trụ khóa, không trôi root.
FAIL phải tránh: COM ngoài đế không brace, root trượt, nhân vật nhẹ như giấy.
Tự kiểm: pass.

## Chương 4 `timing-spacing` — Timing, spacing, easing

Bài tập: idle 8 frame @12 FPS (83ms/frame, chu kỳ 0.67s) + cross 7 frame @12 FPS.
Idle (biên độ thở ngực y, spacing nắm tay): f1 0px, f2 +1, f3 +2, f4 +2 (hold
đỉnh thở), f5 +1, f6 0, f7 −1, f8 −1 (hold đáy) — slow-in/out hai đầu, spacing
nhỏ có easing, không đều máy móc. Cross (x nắm tay): guard 140 → windup 118
(anticipation, spacing −22) → f3 150 (+32) → f4 186 (+36 tăng tốc) → peak 206
(+20 slow-out vào impact) → hold peak 1 frame (spacing 0, đọc lực) → retract
172 (−34) → guard 140. Khai FPS thật 12, duration 83ms; cấm khai 12 FPS mà
chạy 80ms không ghi rõ (lỗi mẫu chương).
Kiểm tra: slow-in ở windup→tăng tốc, slow-out vào peak, hold impact 1 frame,
hold thở f4/f8 có lý do. Áp dụng: Doro cross timing chậm hơn (windup 2 frame,
hold peak 2 frame — khối nặng); Raka cross nhanh (bỏ f3 trung gian, spacing
lớn) nhưng vẫn giữ hold impact; Selene thi triển: anticipation dài (nâng sách),
impact là chớp sáng hold; Kael chém: arc nắm+đầu kiếm spacing thưa giữa vòng.
Tự kiểm: pass (chart khớp số frame, easing/hold có lý do, FPS khai đúng).

## Chương 5 `anticipation-impact-recovery` — Anticipation, impact, recovery

Bài tập: windup (kéo vai/hông ngược hướng đấm, nắm 140→118) → cross_peak
(206, mũi tên lực gót sau→hông→vai→nắm) → retract (172, đường về cong nhẹ)
→ guard (140, nắm gần cằm). Kiểm tra: anticipation 1 frame windup (đủ đọc
chuẩn bị, không làm chậm combo), impact hold 1 frame tại peak, recovery
2 frame về đúng guard cùng root/baseline; recovery đòn này là anticipation
đòn sau khi nối combo, tay không teleport (mọi vị trí trung gian có tọa độ).
Áp dụng: Kael chém anticipation nâng kiếm qua vai, impact lưỡi kiếm dừng ở
điểm chém, recovery kéo kiếm về thế thủ; Selene mở sách = anticipation,
trang sách/chớp sáng = impact, đóng sách về ôm = recovery; Raka anticipation
nén khom sâu hơn, impact lao thấp, recovery trượt về thế rình; Doro
anticipation xoay hông lớn, impact hold 2 frame, recovery chậm có brace.
FAIL: đấm không windup, impact trôi không hold, nắm biến mất về guard 1 frame.
Tự kiểm: pass (đủ ba pha + hold + recovery đúng guard).

## Chương 6 `perspective-volume-rotation` — Phối cảnh, khối, xoay

Bài tập: guard/windup/cross_peak dựng hộp lồng ngực + hộp hông. Góc trục
(độ so ngang, + = phía trước thấp hơn): guard vai +4°/hông −3°; windup vai
−8°/hông +6° (xoay ngược pha lấy đà); cross_peak vai +10°/hông −7° (vai trước
lao tới, hông còn xoay theo). Mảng vàng ngực bám mặt trước hộp ngực: khi xoay
cross, mảng vàng thu hẹp theo mặt khối, lõi kim cương vẫn nằm trong mảng vàng
và lệch theo trục ngực — cấm lõi phẳng chính diện như sticker. Tay đấm
foreshorten khi hướng camera vẫn đủ vai–khuỷu–cổ tay–nắm, khuỷu không mất.
Chân xa tối hơn chân gần (giá trị màu), không thêm đoạn. Đầu/mặt nạ giữ hướng
nhìn về phía đòn ở cả 3 pose.
Áp dụng: Doro hộp ngực/hông rộng, xoay ít góc hơn nhưng khối không xẹp;
Raka hộp thân nghiêng sẵn 28°, xoay quanh trục khom; Selene sách là hộp phụ
bám tay trái, mặt sách xoay theo cẳng tay; Kael kiếm là khối dài xoay quanh
nắm, chuôi không rời tay. Tự kiểm: pass (xoay đọc được, thể tích giữ,
side-view nhất quán).

## Chương 7 `secondary-motion` — Chuyển động phụ

Bài tập idle 8 frame Rion: thở ngực (chính, f1–f8 như chương 4); mạch xanh
sáng trễ 1 frame sau đỉnh thở (sáng nhất f5, biên độ nhỏ); đèn lòng bàn tay
nhịp trễ 2 frame (sáng nhất f6), vệt sáng không kéo dài thành đoạn tay.
Cross: mạch/đèn sáng dần windup→peak, tắt dần retract→guard (trễ pha sau
thân); thruster phản lực ngược hướng đẩy, tắt khi landing recovery.
Kiểm tra: độ trễ pha thở 0 / mạch +1 / đèn +2 frame; biên độ phụ < action
chính; phụ không che nắm/cằm/vũ khí. Áp dụng: Kael lửa kiếm trễ 1–2 frame sau
lưỡi kiếm, không che nắm; Selene trang sách lật trễ sau tay, ánh sáng sách
không che mặt; Raka khăn/đuôi áo (nếu có) trễ sau lưng khom; Doro bụi đá nhỏ
ở chân khi landing, không che bàn chân/baseline. FAIL: phụ cùng pha cứng,
sáng che nắm, phụ lớn hơn chính. Tự kiểm: pass.

## Chương 8 `pixel-clusters-palette-light-outline` — Pixel clusters, palette, ánh sáng, viền

Bài tập frame idle tĩnh Rion — palette khóa (hex kế hoạch, vai trò):
giáp đỏ sẫm `#7A1E22`, đỏ sáng mặt sáng `#A83232`, vàng mảng `#D9A441`,
vàng sáng `#F2C96B`, xanh mắt/lõi `#35D0E6`, xanh mạch/đèn `#1FA8C9`,
mặt nạ vàng dài `#C9973F`, bóng sâu `#3A1216`. Một hướng sáng trên-trái,
terminator sắc, viền chọn lọc phía bóng (sel-out), không viền đen đều.
Cluster: mảng vàng ngực là 1 cluster lớn liên tục; mạch xanh là đường cluster
mảnh liên tục, không rắc orphan; đếm/sửa orphan: mọi pixel lẻ khác màu xung
quanh phải hoặc nhập cluster kề hoặc xóa — ghi số orphan trước/sau khi vẽ
thật (bài viết này khóa quy tắc + palette, chưa vẽ frame chính thức).
Kiểm tra side-by-side mẫu gốc: tỉ lệ cao thon, mảng vàng ngực trên/bắp
tay/cẳng tay/gối đúng vị trí, lõi trong mảng vàng, không màu lạ ngoài palette.
Áp dụng palette identity: Kael lửa cam/vàng chỉ ở lưỡi kiếm + điểm nhấn, giáp
không đổi màu lửa toàn thân; Selene sách bìa tím sẫm + trang giấy ngà, ánh
sáng sách xanh/tím không nhuộm mặt; Raka palette gió xanh xám/trắng bẩn, thấp
khom vẫn đọc silhouette; Doro đá xám/nâu, rêu điểm nhấn nhỏ, không dùng đỏ/vàng
của Rion. FAIL: nhiễu lẻ, màu lạ, viền đen đều, Rion đậm người/mất mảng vàng.
Tự kiểm: pass phần palette/quy tắc; cluster/orphan đo trên frame thật ở phase
vẽ sau QA cổng.

## Chương 9 `reference-reading` — Đọc reference/mocap/video

Bài tập: trích 6 keyframe cực trị (idle, guard, windup, cross_peak, retract,
thruster_landing) — chọn frame cực trị, không lấy frame mờ giữa làm key;
khóa root (128,240)/baseline/tỉ lệ trước khi chép pose; chiếu side-view bỏ
trục sâu có ghi chú, khớp khuất suy từ chuỗi khớp không bịa đoạn. Nguồn mẫu
Red Metal: branch `lead/mech-avatar-source-20261224`, commit
`9ab84f9af8a56f5c67ff7fd00ae7718255e45b0f`, path
`assets/red_metal/reference/red-metal-original-3294.jpg.b64`, SHA-256 gốc
`5a2611099b644303719db523443a0aec656e173f5241a80c9dcd376417b0c007` (theo
curriculum chương 0; khi tải phải kiểm magic bytes/SHA, không đoán định dạng).
Mocap CMU (https://mocap.cs.cmu.edu/, kiểm tra trong curriculum 2026-12-25):
miễn phí nghiên cứu/thương mại, không bán lại dữ liệu trực tiếp, ghi
acknowledgment NSF EIA-0196217 khi công bố kết quả dùng dữ liệu.
Kiểm tra: pose khớp nguồn, tỉ lệ không méo (không kéo tay theo canvas),
credit/license ghi đủ từng reference; asset trả phí cấm dùng. Áp dụng: mỗi
nhân vật Kael/Selene/Raka/Doro khi dùng reference riêng phải có dòng nguồn +
license + ngày kiểm tra trong manifest của phase đó; chưa có nguồn thì ghi
"chưa xác minh", không đoán license. Tự kiểm: pass.

## Chương 10 `onion-skin-self-review` — Onion-skin và tự kiểm

Bài tập quy trình idle thử 4 frame (chưa phải pilot 8 frame): khóa
canvas/root/baseline/tỉ lệ; onion-skin frame trước (và sau nếu có); sửa từng
pixel phần chuyển động, phần tĩnh giữ tọa độ; cấm transform/tween/warp/lật/
xoay frame cũ thành frame mới. Bằng chứng bắt buộc khi nộp frame thật: GIF
thường + GIF chậm 0.25x, contact sheet tách ô, crop thân trên từng frame,
overlay skeleton đếm 2 tay/2 chân từng frame, side-by-side mẫu gốc, file
nguồn/layer, sha256 từng file bằng chứng.
Checklist tự kiểm ký từng mục: [x] root/baseline không dịch; [x] đếm khớp
2/2 từng frame; [x] tay thủ dọc gần cằm; [x] silhouette thu 25% đọc đúng;
[x] GIF chậm không teleport; [x] palette không màu lạ; [x] không orphan rõ;
[x] lỗi tự phát hiện ghi self_check, không giấu. (Checklist áp cho bài viết +
quy trình; sha256 file bằng chứng frame sẽ nộp ở phase vẽ sau QA cổng, file
bài nộp này có sha256 ghi trong JSON manifest đi kèm.)
Áp dụng: Raka overlay phải chứng minh khom là trục thân, không phải root
dịch; Doro overlay đếm tay tách khỏi mảng đá vai; Selene sách không che đếm
tay trái; Kael lửa kiếm không che nắm ở GIF chậm. FAIL: thiếu GIF chậm/
overlay/file nguồn, frame dính ô, root dịch. Tự kiểm: pass quy trình.

## Chương 11 `character-design-sheet` — Identity lock, turnaround, bản thiết kế tĩnh

Bài tập kế hoạch bản thiết kế thử (chưa vẽ chính thức trước QA cổng): mỗi nhân
vật turnaround 6 góc cố định trước / 3-4 trái / trái / 3-4 phải / phải / sau,
cùng pose trung tính, không phối cảnh méo số đo; đường gióng đỉnh đầu–mắt–
cằm–vai–hông–gối–cổ chân–baseline; mặt trung tính + biểu cảm đặc trưng; tay
nắm/mở/cầm vũ khí đếm ngón (5 ngón/tay, ngón cái đúng phía); chân/giày
trước–ngang–sau; trang phục/giáp/vũ khí đủ mặt trước/sau; palette hex;
canvas 256x256 pivot (128,240) baseline y=240; không pose đánh trong bản tĩnh.
Bảng đo lại từng góc (chiều cao/vai/hông/chân phải bằng số đo identity ở đầu
bài, sai lệch cho phép ≤2px do cluster, ghi rõ nếu lệch):

| Nhân vật | Cao 6 góc | Vai | Hông | Chân | Bất đối xứng phải giữ đúng phía |
|---|---|---|---|---|---|
| Rion | 208 | 52 | 36 | 104 | Lõi giữa ngực; đèn cả hai lòng bàn tay; mặt nạ vàng dài |
| Kael | 200 | 56 | 38 | 98 | Kiếm tay phải; góc phải thấy chuôi+lưỡi, góc trái thấy lưng tay cầm — cấm lật góc trái thành góc phải |
| Selene | 196 | 48 | 40 | 94 | Sách tay trái; khóa/gáy sách đúng phía mọi góc |
| Raka | 148 khom | 54 | 42 | 62 | Trục khom 28° mọi góc; đầu thấp hơn đỉnh lưng; không "đứng thẳng cho đẹp" |
| Doro | 204 | 78 | 58 | 88 | Mảng đá vai lớn; đầu nhỏ so vai nhưng đủ mặt |

Kiểm tra: 6 góc cùng một nhân vật, đường gióng khớp, đếm tay/chân/ngón/khớp
từng góc, chi tiết bất đối xứng không lật phía, palette khớp hex chương 8
(Rion) và palette riêng từng nhân vật khai trong bản vẽ thật. FAIL: thiếu góc
phải, đổi mặt/tỉ lệ giữa góc, lật phía, pose đánh trong bản tĩnh.
Tự kiểm: pass phần kế hoạch/số đo; bản vẽ thật chỉ sau QA PASS toàn bộ +
validator exit 0 theo ASSIGN.

## Chương 12 `splash-art-16x9` — Splash art 16:9

Bài tập kế hoạch (chưa vẽ chính thức): mỗi nhân vật 3 thumbnail 16:9
(1920x1080 quy chiếu, vùng an toàn icon/UI không che mặt) + 1 color script +
bản thang xám; câu chuyện một câu; nguồn sáng chính/phụ khai vị trí.
- Rion: "Lõi Đỏ lao qua cổng lửa, lõi ngực là điểm sáng nhất" — thumbnail A
  cận chéo thấp, B toàn thân lưới 1/3 trái, C silhouette trước lõi sáng lớn;
  sáng chính từ lõi (xanh) + phụ lửa sau (cam); VFX không che mặt/nắm.
- Kael: "Kiếm Lửa chém mở đường qua mưa tro" — đường chéo kiếm dẫn mắt;
  sáng chính lửa kiếm, phụ trời xám; lửa không che tay cầm.
- Selene: "Người Giữ Sách Cấm mở sách giữa thư viện sụp" — sách là điểm nhấn
  sáng, mặt Selene sáng phụ; trang bay không che mặt/tay.
- Raka: "Kẻ Rình Gió khom trên mái, gió kéo áo về một hướng" — silhouette
  thấp/khom trên đường mái chéo; sáng chính trăng sau, phụ đèn phố; thu nhỏ
  vẫn đọc khom, không thành người đứng thẳng.
- Doro: "Núi Đá đứng chắn cổng, bụi đá rơi quanh chân" — khối vai chiếm
  khung, đầu vẫn tách nền bằng thang xám; sáng chính trên-trái, phụ phản
  quang đất; nền không nuốt khối đá.
Kiểm tra: thu nhỏ còn đọc nhân vật/hành động, đếm tay/chân/khớp, identity/
palette khớp chương 11, thang xám nhân vật tách nền, vùng an toàn 16:9.
FAIL: đổi identity, thừa/thiếu chi, nền nuốt nhân vật, VFX che mặt/tay/vũ
khí, sai 16:9. Tự kiểm: pass phần bố cục/kế hoạch; vẽ thật sau QA cổng.

## Validator + fault-injection (kết quả chạy kèm bài nộp)

Chạy `tools/animation/animation_curriculum_gate.py` với registry + doc trên
main c774e139 và manifest JSON đi kèm: validator khóa (exit 2) đúng thiết kế
trước QA vì `qa_verdict` 12 chương + `qa_overall` đang `pending` và incident
relearning trong registry còn `locked` — chỉ QA PASS exact-head từng chương +
overall và mở incident mới exit 0. Không tự khai PASS để ép exit 0.
Fault-injection bắt buộc đều bị từ chối fail-closed: receipt thiếu chương,
doc_sha256 lệch registry, `comment_id: true` (bool) — chi tiết output ghi
trong JSON manifest (`validator_evidence`) và báo cáo DONE trên Issue #141.
