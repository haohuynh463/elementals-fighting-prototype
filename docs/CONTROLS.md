# Điều khiển — đánh thường combo + Skill 1 + Skill 2 + tuyệt chiêu

> Trạng thái: **spec đã chốt hướng, chưa tuyên bố đã triển khai**. Tài liệu
> này ghi quyết định của Hào tối 24/12/2026 (Issue #141, ASSIGN Lead
> `8038890961` 23:06:20+07 và các AMEND Red Metal `8038927480`,
> roster-sync/identity `8039111733`, combo counts `8039237609`,
> nội tại/HUD `8039293263`, sửa trùng khuôn skill theo phản biện Gemini
> `8039379069`, animation/VFX Gemini `8039449669`, gần giống Gemini +
> frame vẽ tay mới `8039618653`). Chỉ gọi là đã triển khai/lưu bền khi có PR của
> Character/Content + QA PASS exact-head + Lead merge `main` kèm SHA.
> Đây là ngoại lệ game do Hào trực tiếp yêu cầu trước cổng hạ tầng;
> process FAIL / pilot FAIL / breaker gate vẫn mở, tài liệu này không
> tuyên bố cổng hạ tầng đạt.

## Nguyên tắc điều khiển mới

- Bỏ ba nút **Đánh 1 / Đánh 2 / Đánh 3** riêng. Thay bằng **một nút
  đánh thường**: bấm lặp trong cửa sổ combo để nối lần lượt đủ chuỗi
  combo của nhân vật.
- **Skill 1** và **Skill 2** là hai chiêu riêng theo từng nhân vật,
  gắn hình tượng/nguyên tố của nhân vật đó.
- **Tuyệt chiêu** giữ cơ chế riêng (tích nộ rồi kích hoạt), không gộp
  vào combo/Skill 1/Skill 2.
- Số đòn combo đánh thường bắt buộc (`normal_combo_counts`):

  | Nhân vật | Id kỹ thuật | Số đòn combo đánh thường |
  | --- | --- | --- |
  | Fire Knight | `fire_knight` | đúng **3** đòn |
  | Wind Hashashin | `wind_hashashin` | đúng **4** đòn |
  | Ground Monk | `ground_monk` | đúng **3** đòn |
  | Red Metal | `red_metal` | đúng **3** đòn |

  Không tự nối thêm đòn ngoài số đã chốt, không thiếu đòn cuối. Mỗi
  đòn phải phân biệt được bằng animation (anticipation/active/recovery
  rõ), hitbox hoặc marker kiểm chứng; preview/contact sheet/QA phải
  đếm và đối chiếu đúng số đòn từng nhân vật.

## Mapping bàn phím / cảm ứng

| Hành động | Bàn phím | Nút cảm ứng (HUD) | Ghi chú |
| --- | --- | --- | --- |
| Di chuyển trái/phải | `A` / `D` | nút trái / phải | Chọn nhân vật cũng dùng `A`/`D` |
| Chọn nhân vật | `Enter` hoặc `J` | chạm thẻ nhân vật | CPU là nhân vật kế tiếp, wrap cuối → đầu |
| Nhảy | phím nhảy hiện hành của game | nút NHẢY | Owner Character/Content khai báo phím cụ thể trong DONE; QA kiểm khớp khai báo |
| Đỡ / lăn | phím đỡ/lăn hiện hành của game | nút ĐỠ / LĂN | Nếu hệ hiện tại chỉ hỗ trợ một trong hai, ghi rõ missing/blocker trong `docs/ROSTER_ANIMATION_SKILLS.md` |
| Đánh thường (combo) | `J` | nút **ĐÁNH** | Một nút duy nhất, bấm lặp trong cửa sổ combo |
| Skill 1 | `K` | nút **SKILL 1** | Chiêu riêng theo nhân vật, có cooldown/tài nguyên |
| Skill 2 | `L` | nút **SKILL 2** | Chiêu riêng theo nhân vật, có cooldown/tài nguyên |
| Tuyệt chiêu | `U` | nút **TUYỆT CHIÊU** | Chỉ kích hoạt khi đủ nộ theo cơ chế hiện hành |

Nhãn HUD/help hiện hành phải là ĐÁNH / SKILL 1 / SKILL 2 / TUYỆT CHIÊU;
không còn nhãn Đánh 1/2/3 hay Attack 1/2/3 làm điều khiển hiện hành
(chỉ được nhắc khi mô tả mapping cũ → mới).

## Combo đánh thường: cửa sổ, nối chuỗi, reset

- Bấm đánh thường lần đầu mở đòn 1 và mở **cửa sổ combo** (combo
  window). Bấm lặp trong cửa sổ để nối đòn kế tiếp theo đúng thứ tự
  tới đòn cuối của chuỗi (3/4/3/3 theo nhân vật).
- Độ dài cửa sổ combo (ms), thời gian anticipation/active/recovery
  từng đòn và rule khi bấm thừa sau đòn cuối (wrap về đòn 1 hay giữ
  đòn cuối) là hằng số owner Character/Content phải khai báo trong
  DONE/docs của PR triển khai; QA kiểm hành vi khớp số đã khai báo,
  không kiểm theo số tự đoán. Tài liệu này không bịa số chưa chốt.
- **Reset về đòn đầu** khi: hết cửa sổ combo; bị ngắt/trúng đòn giữa
  chuỗi; lăn; nhảy; dùng Skill 1/Skill 2/tuyệt chiêu. Trường hợp bị
  đỡ/hụt có reset hay không phải ghi rõ trong rule owner khai báo và
  kiểm chứng từng trường hợp.
- Bấm thừa sau đòn cuối không được kẹt trạng thái, không nhảy stage
  lạ, không nối thêm đòn ngoài số đã chốt.
- Tương tác nội tại trong combo (chi tiết ở
  `docs/ROSTER_ANIMATION_SKILLS.md`): đòn cuối Fire Knight để lại vệt
  than nóng và kích nổ Dấu lửa; đòn 4 Wind Hashashin chỉ lướt
  xuyên/mở góc sau lưng nếu đòn trước trúng, trượt thì dừng trước mặt
  đối thủ và hở sườn; đòn cuối Ground Monk chuyển giáp Quán tính đá
  thành chấn động/phản đòn; đánh thường Red Metal tiêu hao nhiệt để
  tăng sát thương/áp lực cự ly gần.

## Skill 1 / Skill 2: cooldown, tài nguyên, nhiệt

- Mỗi Skill 1/Skill 2 có cooldown riêng theo nhân vật; bấm khi đang
  cooldown hoặc thiếu tài nguyên thì không kích hoạt, không trừ tài
  nguyên hai lần, và HUD/nút phải hiện trạng thái không dùng được rõ
  ràng (mờ/đếm ngược/đổi màu).
- Hằng số cooldown, chi phí tài nguyên, sát thương, tầm và thời gian
  anticipation/active/recovery từng skill do owner Character/Content
  khai báo trong DONE; QA kiểm marker cooldown/tài nguyên khớp khai
  báo, gồm ca bấm sớm.
- Red Metal dùng thêm **nhiệt** (nội tại Nhiệt động cơ): Skill 1,
  Skill 2 và tuyệt chiêu tăng nhiệt; đánh thường tiêu hao nhiệt để
  tạo thêm sát thương/áp lực cự ly gần (xả nhiệt có chủ đích); nhiệt
  vừa tăng sát thương đánh thường; quá nhiệt thì tạm mất phản lực và
  tia năng lượng (khóa Skill 1 lướt phản lực, Skill 2 tia tay, tuyệt
  chiêu tia ngực), chậm lại và hở sườn nhưng xả khói/nhiệt cự ly gần,
  tới khi nguội mới dùng lại được. Đánh thường vẫn dùng được khi quá
  nhiệt. Ngưỡng nhiệt, lượng tăng/tiêu hao, tốc độ nguội và thời gian
  khóa quá nhiệt là hằng số owner khai báo; HUD hiện nhiệt, ngưỡng
  quá nhiệt và trạng thái nguội.
- Skill 2 Red Metal (tia tay) khi nạp tia phải **đứng yên hoặc chậm
  rõ** theo hằng số khai báo, không vừa chạy nhanh vừa nạp.
- Tuyệt chiêu: chưa đủ nộ bấm `U`/nút TUYỆT CHIÊU thì không kích hoạt;
  đủ nộ kích hoạt trừ nộ đúng một lần; đỡ/hụt theo hệ hiện tại.

## Mapping chiêu cũ → mới (toàn roster)

Chiêu cũ Attack 2/Attack 3 được map thành Skill 1/Skill 2 (variant
giữ hình tượng/nguyên tố), chiêu nào không liên quan hình tượng thì
sửa/thay trong scope triển khai và ghi mapping cũ → mới + lý do.
Không để skill nguyên tố của nhân vật này sang nhân vật khác.

| Nhân vật | Đánh thường (combo) | Skill 1 (`K`) | Skill 2 (`L`) | Tuyệt chiêu (`U`) |
| --- | --- | --- | --- | --- |
| Fire Knight | 3 đòn kiếm lửa; đòn 3 để lại vệt than nóng ngắn trên mặt đất (Kiếm nhiệt & Tàn tro) | Chém than hồng tầm gần, tích Dấu lửa | Sóng lửa: cắm kiếm, cột nhiệt/khói bốc tại điểm cắm để phạt đối thủ nhảy sớm | Kiếm lửa/tàn tro diện rộng, kích nổ Dấu lửa |
| Wind Hashashin | 4 đòn dao/gió; đòn 4 Cắt luồng gió chỉ xuyên ra sau lưng nếu đòn trước trúng, trượt thì hở sườn | Dao gió chớp tầm trung, tích Nhịp gió | Lưỡi gió đổi hướng nhẹ theo phím giữ | Bão dao/gió tốc độ |
| Ground Monk | 3 đòn đấm đá/đất; đòn cuối chuyển giáp Quán tính đá thành chấn động | Chấn động quán tính: tiêu giáp thành phản đòn/chấn động | Cột đá dựng từ mặt đất (không trùng khuôn sóng đất) | Địa chấn/núi đá |
| Red Metal | 3 đòn giáp máy nặng, startup/recovery nặng; tiêu hao nhiệt tăng áp lực gần | Lướt phản lực (mặt đất và trên không), tăng nhiệt | Tia tay: nạp tia đứng yên/chậm rõ rồi bắn, tăng nhiệt | Tia ngực lớn, tăng nhiệt mạnh |

Tên/mô tả skill trên là spec định hướng theo hình tượng; hằng số cân
bằng và tên hiển thị cuối cùng do owner Character/Content chốt trong
PR triển khai và QA verdict exact-head, không ghi là đã đạt trước
bằng chứng đó.

## HUD trạng thái nội tại

HUD phải hiện trạng thái nội tại của cả hai phía đủ để người chơi và
QA đọc được lúc kích hoạt, lúc duy trì và lúc hết hiệu lực/reset:

| Nhân vật | Nội tại | HUD phải hiện |
| --- | --- | --- |
| Fire Knight | Dấu lửa | Số dấu cháy trên đối thủ và/hoặc thời gian cháy còn lại |
| Wind Hashashin | Nhịp gió | Mức nhịp và hiệu lực còn lại (tốc độ/hồi Skill 1) |
| Ground Monk | Quán tính đá | Lượng giáp đá hiện có |
| Red Metal | Nhiệt động cơ | Nhiệt hiện tại, ngưỡng quá nhiệt, trạng thái nguội/khóa phản lực-tia |

HUD không hiện trạng thái, hoặc nội tại không hết hiệu lực đúng rule,
là QA FAIL. Chi tiết rule tích lũy/ngưỡng/thời lượng/tiêu hao-reset
ở `docs/ROSTER_ANIMATION_SKILLS.md`.

## HUD cảm ứng đã tích hợp (Dev-Presentation, Issue #141)

Nút cảm ứng hiện hành trong game: ĐÁNH (`J`) / SKILL 1 (`K`) /
SKILL 2 (`L`) / TUYỆT CHIÊU (`U`, cần 50 nộ), bố cục và trạng thái
nút theo `docs/HUD_TOUCH_POLISH.md`. Thiết kế mix Red Metal chốt
25/12/2026 (amend `8059013267`) supersede phần Red Metal ở các bảng
trên khi triển khai gameplay: combo **4** đòn, Skill 1 Repulsor Shot
(bấm bắn tia, giữ nạp tia lớn hơn + tăng nhiệt), Skill 2 Thruster
Assault (lao đa hướng), tuyệt chiêu Arc Reactor Overload, nội tại
Arc Charge (tối đa 4, đủ 4 vào Charged) + Nhiệt động cơ hiển thị
riêng trên HUD. Hằng số gameplay vẫn do owner khai báo; HUD chỉ đọc
state, không tự chốt số cân bằng.

## Preview acceptance (điều khiển)

- Preview phải lấy từ **game thật** (video/GIF/chuỗi ảnh/contact sheet
  gắn nhãn thời gian), kèm head SHA và lệnh tái tạo; animation avatar
  không tính là preview game.
- Preview/contact sheet phải đếm được từng đòn combo của cả 4 nhân
  vật (3/4/3/3), gồm keyboard và touch, và thể hiện: combo bấm lặp
  trong cửa sổ, reset khi hết cửa sổ/bị ngắt, Skill 1/Skill 2 từng
  nhân vật, tuyệt chiêu, HUD nội tại lúc kích hoạt–duy trì–hết hiệu
  lực, Red Metal nạp tia đứng yên/chậm và quá nhiệt mất phản lực/tia.
- Preview/contact sheet phải gắn nhãn character/action/phase và
  `frame_source=newly_hand_drawn` cho mọi frame dùng trong game.
- Thiếu preview hoặc không đếm được số đòn thì không PASS phần
  preview/combo; blocker preview phải ghi cụ thể + owner + mốc bổ
  sung, không waive bằng mô tả.

## Animation/VFX khi điều khiển (AMEND `8039449669`, `8039618653`)

Mỗi combo/Skill 1/Skill 2/tuyệt chiêu phải đọc được anticipation →
active → recovery/follow-through, vệt hiệu ứng đúng nguyên tố/hình
tượng, và nội tại nhìn thấy đồng thời trên nhân vật/đối thủ và HUD
(Dấu lửa nứt đỏ cam; Nhịp gió quanh cổ chân; Quán tính đá mảng đá bám
thân; Nhiệt động cơ khe tản nhiệt đổi màu/xì khói khi quá nhiệt).
Chi tiết từng nhân vật/action ở `docs/ROSTER_ANIMATION_SKILLS.md`
mục "Animation/VFX spec theo mô tả Gemini". Mô tả Gemini là định
hướng **gần giống cũng được**: không FAIL chỉ vì lệch chi tiết nhỏ
nếu đọc rõ action, đủ pha chính và VFX đúng chất nhân vật. Mọi frame
dùng trong game phải là frame vẽ tay mới
(`frame_source=newly_hand_drawn`); frame gốc chỉ làm mẫu hình tượng,
cấm kéo/duỗi, thu/phóng, lật, xoay, tween, warp/morph frame cũ để
giả animation, và tween/VFX không được che thiếu tư thế. QA FAIL khi
sai action, thiếu pha chính anticipation/active/recovery, VFX sai
chất, lệch hình tượng rõ, preview không chứng minh được
action/pha/nguồn frame, hoặc frame là transform của frame cũ.
Preview game thật phải thể hiện các pha này; thiếu
frame/VFX/action ghi missing/blocker, không dùng ảnh tĩnh giả lập
để tuyên bố hoàn thành.
