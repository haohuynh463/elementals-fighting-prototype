# Roster — đồng bộ animation, skill và nội tại toàn roster

> Trạng thái: **spec đã chốt hướng, chưa tuyên bố đã triển khai**.
> Ghi quyết định của Hào tối 24/12/2026 (Issue #141): 23:01–23:05+07
> prototype nhân vật giáp máy giữ hình tượng avatar của Lead, tên
> **Red Metal**, không có ý định phát hành, muốn xem preview animation
> trong game thật; 23:06–23:07+07 thân tầm trung linh hoạt; 23:10+07
> đồng bộ animation/skill toàn roster, frame vẽ thêm phải giống 100%
> nhân vật gốc, skill phải liên quan hình tượng; 23:17+07 số đòn combo
> đánh thường từng nhân vật; 23:18+07 nội tại đặc biệt từng nhân vật +
> HUD; 23:22+07 sửa trùng khuôn skill/tương tác nội tại theo phản
> biện Gemini; 23:25+07 animation/VFX theo mô tả Gemini;
> 23:31–23:32+07 animation/VFX gần giống Gemini được, nhưng mọi
> frame dùng trong game phải vẽ tay mới (`newly_hand_drawn`).
> ASSIGN Lead `8038890961`, AMEND `8038927480`, `8039111733`,
> `8039237609`, `8039293263`, `8039379069`, `8039449669`,
> `8039618653` (thay tiêu chí exact-detail `8039536104` ở phần độ
> giống).
> Chỉ gọi là đã xong/lưu bền khi có PR triển khai của Character/Content
> + QA PASS exact-head + Lead merge `main` kèm SHA. Đây là ngoại lệ
> game do Hào trực tiếp yêu cầu trước cổng hạ tầng; process FAIL /
> pilot FAIL / breaker gate vẫn mở.

## Roster và định danh

| Nhân vật | Id kỹ thuật | Hình tượng/nguyên tố | Combo đánh thường |
| --- | --- | --- | --- | --- | --- | --- |
| Fire Knight | `fire_knight` | Lửa, kiếm lửa, than/tàn tro | đúng 3 đòn |
| Wind Hashashin | `wind_hashashin` | Gió, tốc độ, dao/lướt khí | đúng 4 đòn |
| Ground Monk | `ground_monk` | Đất, đấm đá, chấn động | đúng 3 đòn |
| Red Metal | `red_metal` | Giáp máy tầm trung linh hoạt, phản lực, tia năng lượng, nhiệt | đúng 3 đòn |

- Red Metal lấy hình mẫu avatar hiện tại của Lead, giữ nguyên hình
  tượng và tỉ lệ, **không phóng to thành tank/khổng lồ**. Thân tầm
  trung, di chuyển/nhảy/lướt phản lực cơ động vừa; điểm yếu là đòn
  thường startup/recovery nặng, đứng yên hoặc chậm rõ khi nạp tia,
  quá nhiệt mất phản lực/tia. Không để hai nhân vật trùng: id hiện
  hành là `red_metal`; tên/id cũ chỉ được nhắc như alias lịch sử nếu
  cần tương thích, không tạo thẻ nhân vật riêng.
- Hào không có ý định phát hành prototype này. Repo đang public nên
  asset đưa vào repo là rủi ro lộ asset trên GitHub; nếu đổi ý phát
  hành/thương mại phải thay hoặc nguyên bản hoá asset trước phát
  hành, kiểm chứng license/credit theo quy tắc asset của đội. Tài
  liệu này không tuyên bố asset hết bản quyền.
- CPU là nhân vật kế tiếp trong roster, wrap từ cuối về đầu; chọn
  nhân vật bằng keyboard (`A`/`D` + `Enter`/`J`) và chuột/cảm ứng.

## Identity gate — frame vẽ thêm giống 100% nhân vật gốc

"Giống 100% nhân vật gốc" là tiêu chí nghiệm thu thị giác của Hào:

- Frame vẽ thêm chỉ được nối dài/trace theo sprite gốc: giữ nguyên
  thiết kế, palette, silhouette, tỉ lệ cơ thể, trang phục/giáp, vũ
  khí, tóc/mặt nạ, đặc điểm nhận diện và độ dày pixel. Không redesign,
  không đổi giới tính/tuổi/dáng/màu/chủ đề, không thay bằng nhân vật
  AI khác.
- Mỗi nhân vật phải có nguồn đối chiếu: sprite/frame gốc + path/hash
  nếu lấy được; contact sheet side-by-side cùng tỉ lệ giữa gốc và
  frame mới. Frame gốc/avatar/frame cũ chỉ làm mẫu hình tượng, tỉ
  lệ, palette, trang phục/giáp, vũ khí và đặc điểm nhận diện.
- **Hand-drawn gate (AMEND `8039618653`):** mọi frame animation dùng
  trong game phải là frame vẽ tay mới theo tư thế action của frame
  đó, nguồn ghi `frame_source=newly_hand_drawn`. Cấm lấy frame cũ
  kéo/duỗi, thu/phóng, lật, xoay, tween, warp/morph hoặc biến dạng
  khác để giả animation/thay frame vẽ mới. Tween/VFX chỉ bổ trợ
  chuyển động/hiệu ứng quanh frame đã vẽ mới, không che thiếu tư thế
  và không biến một frame cũ thành chuỗi frame. Phát hiện transform
  frame cũ thay vẽ mới là **FAIL** phần tương ứng.
- QA đối chiếu contact sheet + preview game thật. Frame mới lệch rõ
  thiết kế/palette/silhouette/tỉ lệ/trang phục/vũ khí là **FAIL**.
  Riêng độ giống mô tả Gemini: gần giống được chấp nhận (xem mục
  Animation/VFX), không FAIL chỉ vì lệch chi tiết nhỏ.
- Animation từng đòn phải có anticipation/active/recovery rõ; vệt
  hiệu ứng đúng nguyên tố/hình tượng của nhân vật.

## Bảng đồng bộ animation 4 nhân vật × 9 state

Toàn roster phải đồng bộ tối thiểu 9 state sau nếu hệ hiện tại hỗ
trợ. Thiếu state/frame thì bổ sung frame vẽ tay mới
(`newly_hand_drawn`) đúng identity gate; tween/VFX chỉ bổ trợ quanh
frame đã vẽ mới. State nào hệ chưa hỗ trợ
phải ghi missing/blocker/owner/mốc bổ sung ở bảng cuối tài liệu,
không tuyên bố đủ.

| State | Fire Knight | Wind Hashashin | Ground Monk | Red Metal |
| --- | --- | --- | --- | --- |
| `idle` | Kiếm lửa cháy nhẹ | Dao/gió lượn quanh thân | Thế đứng trầm, bụi đất nhẹ | Giáp máy tầm trung, đèn/lõi sáng, hơi nhiệt nhẹ |
| `move` | Chạy kiếm lửa | Lướt gió nhanh | Bước nặng chắc | Bước cơ động vừa, phản lực phụ trợ ngắn |
| `jump` | Nhảy chém lửa | Nhảy/lướt khí | Nhảy đấm đá | Nhảy + phản lực ngắn |
| `block-or-roll` | Đỡ kiếm/lăn lửa | Lăn gió | Đỡ tích giáp Quán tính đá | Đỡ giáp máy/lăn cơ động |
| `normal-combo` | 3 đòn, đòn 3 vệt than nóng | 4 đòn, đòn 4 Cắt luồng gió có điều kiện trúng | 3 đòn, đòn cuối chuyển giáp thành chấn động | 3 đòn nặng, tiêu hao nhiệt tăng áp lực gần |
| `skill1` | Chém than hồng, tích Dấu lửa | Dao gió chớp, tích Nhịp gió | Chấn động quán tính, tiêu giáp | Lướt phản lực, tăng nhiệt |
| `skill2` | Sóng lửa cắm kiếm, cột nhiệt/khói | Lưỡi gió đổi hướng nhẹ theo phím giữ | Cột đá dựng từ mặt đất | Tia tay, nạp tia đứng yên/chậm rõ |
| `ultimate` | Kiếm lửa/tàn tro diện rộng | Bão dao/gió | Địa chấn/núi đá | Tia ngực lớn |
| `hit-or-ko` | Trúng đòn/KO lửa tắt dần | Trúng đòn/KO gió tan | Trúng đòn/KO giáp đá vỡ | Trúng đòn/KO quá nhiệt/xả khói, đèn tắt |

Preview từ game thật phải có từng nhân vật và từng action đã làm,
hoặc bảng missing/blocker theo nhân vật/action. Animation avatar
không thay animation game.

## Skill identity và mapping chiêu cũ → mới

Skill phải gắn hình tượng/nguyên tố: Fire Knight = lửa/kiếm lửa;
Wind Hashashin = gió/tốc độ/dao hoặc lướt khí; Ground Monk =
đất/đấm đá/chấn động; Red Metal = máy móc/phản lực/tia năng lượng/
nhiệt. Không để skill nguyên tố của nhân vật này sang nhân vật khác.
Chiêu cũ Attack 2/Attack 3 map thành Skill 1/Skill 2; chiêu cũ không
liên quan hình tượng thì sửa/thay trong scope triển khai, ghi mapping
cũ → mới + lý do trong PR/DONE.

Sửa trùng khuôn skill theo phản biện Gemini (bắt buộc, thay thế phần
mâu thuẫn trước đó): bộ skill không còn trùng khuôn lao/lướt/sóng
đất giữa các nhân vật; combo có nhịp gãy/tương tác nội tại; nội tại
tạo quyết định chơi thật.

| Nhân vật | Skill 1 | Skill 2 | Tuyệt chiêu | Điểm khác khuôn |
| --- | --- | --- | --- | --- |
| Fire Knight | Chém than hồng tầm gần, tích Dấu lửa | Sóng lửa: cắm kiếm, cột nhiệt/khói bốc tại điểm cắm phạt đối thủ nhảy sớm | Kiếm lửa/tàn tro diện rộng, kích nổ Dấu lửa | Kiểm soát mặt đất bằng vệt than nóng (đòn 3 combo) + cột nhiệt/khói |
| Wind Hashashin | Dao gió chớp tầm trung, tích Nhịp gió | Lưỡi gió đổi hướng nhẹ theo phím giữ | Bão dao/gió tốc độ | Đòn 4 combo Cắt luồng gió chỉ xuyên ra sau lưng nếu đòn trước trúng; trượt thì dừng trước mặt và hở sườn |
| Ground Monk | Chấn động quán tính: chuyển giáp thành chấn động/phản đòn | Cột đá dựng từ mặt đất | Địa chấn/núi đá | Quán tính đá: giáp tích khi đứng/đỡ, chuyển hoá khi tấn công, di chuyển không mất trắng giáp |
| Red Metal | Lướt phản lực mặt đất/trên không, tăng nhiệt | Tia tay: nạp tia đứng yên/chậm rõ rồi bắn, tăng nhiệt | Tia ngực lớn, tăng nhiệt mạnh | Xả nhiệt có chủ đích bằng đánh thường; quá nhiệt hở sườn nhưng xả khói/nhiệt cự ly gần |

Hằng số cooldown/tài nguyên/nhiệt/sát thương/tầm và thời gian
anticipation/active/recovery từng skill do owner Character/Content
khai báo trong DONE; tài liệu này không bịa số chưa chốt. Điều khiển
và cooldown/HUD chi tiết ở `docs/CONTROLS.md`.

## Nội tại từng nhân vật (character passives)

Mỗi nội tại phải có rule tích lũy, ngưỡng kích hoạt, thời lượng,
tiêu hao/reset, tương tác với combo/Skill 1/Skill 2/tuyệt chiêu và
giới hạn cân bằng ghi rõ. Preview/QA kiểm chứng cả lúc kích hoạt,
lúc duy trì và lúc hết hiệu lực/reset; HUD không hiện trạng thái
hoặc nội tại không hết hiệu lực đúng rule là FAIL. Hằng số cụ thể
(ngưỡng, thời lượng, lượng tăng/giảm) do owner khai báo trong DONE.

### Fire Knight — Nội tại Dấu lửa (Kiếm nhiệt & Tàn tro)

- Tích lũy: đòn/skill trúng tích dấu cháy lên đối thủ.
- Ngưỡng/hiệu lực: đủ dấu gây cháy theo thời gian; đòn cuối chuỗi
  combo 3 đòn để lại vệt than nóng ngắn trên mặt đất và kích nổ nhẹ
  Dấu lửa, tiêu hao hoặc reset dấu theo rule owner ghi rõ.
- Tương tác: Skill 2 Sóng lửa có cột nhiệt/khói tại điểm cắm kiếm để
  phạt đối thủ nhảy sớm; tuyệt chiêu kích nổ dấu diện rộng.
- HUD: số dấu/thời gian cháy trên đối thủ hoặc thanh trạng thái
  tương đương.

### Wind Hashashin — Nội tại Nhịp gió

- Tích lũy: đánh trúng hoặc lướt thành công tích nhịp.
- Hiệu lực: nhịp tăng tốc di chuyển và giảm hồi Skill 1.
- Tiêu hao/reset: bị trúng đòn mất một phần nhịp; hết thời lượng
  nhịp giảm dần theo rule owner ghi rõ.
- Tương tác: đòn 4 combo Cắt luồng gió chỉ lướt xuyên/mở góc sau
  lưng nếu đòn trước trúng, trượt thì dừng trước mặt đối thủ và hở
  sườn; Skill 2 Lưỡi gió đổi hướng nhẹ theo phím giữ.
- HUD: mức nhịp và hiệu lực còn lại.

### Ground Monk — Nội tại Quán tính đá

- Cơ chế này **thay thế** cơ chế Thân đá cũ.
- Tích lũy: đứng yên hoặc đỡ đòn tích giáp đá; giáp tăng kháng ngắt
  và giảm sát thương.
- Chuyển hoá/tiêu hao: đòn cuối combo hoặc Skill 1 chuyển giáp thành
  chấn động/phản đòn; Skill 2 tiêu hao một phần giáp theo rule owner
  ghi rõ; **di chuyển không mất trắng giáp**.
- HUD: lượng giáp đá hiện có.

### Red Metal — Nội tại Nhiệt động cơ

- Tích lũy: Skill 1/Skill 2/tuyệt chiêu tăng nhiệt.
- Hiệu lực/xả nhiệt có chủ đích: nhiệt vừa tăng sát thương đánh
  thường; đánh thường tiêu hao nhiệt để tạo thêm sát thương/áp lực
  cự ly gần.
- Quá nhiệt: tạm mất phản lực và tia năng lượng (khóa Skill 1 lướt
  phản lực, Skill 2 tia tay, tuyệt chiêu tia ngực), chậm lại và hở
  sườn nhưng xả khói/nhiệt cự ly gần, không chỉ là debuff chờ hết
  giờ; tới khi nguội mới dùng lại phản lực/tia. Đánh thường vẫn dùng
  được khi quá nhiệt.
- HUD: nhiệt hiện tại, ngưỡng quá nhiệt và trạng thái nguội.

## Missing / blocker / owner / evidence gate

Chưa có bằng chứng triển khai nào được tuyên bố trong tài liệu này.
Các phần sau là việc đang giao/gated, chỉ đóng khi có evidence tương
ứng:

| Mục | Owner | Blocked by | Deadline-review | Evidence gate |
| --- | --- | --- | --- | --- |
| Prototype Red Metal + điều khiển combo/Skill 1/Skill 2 + đồng bộ roster (`content-mech-avatar-prototype-controls-20261224-2306`) | Character/Content | Không tranh `scripts/main.gd` với slice khác; asset/license gate | Theo work order Content (deadline 05:00+07 25/12/2026) | PR + preview game thật + QA PASS exact-head + merge SHA |
| Preview/contact-sheet harness toàn roster | Dev-Platform | Content prototype PR/head để chụp | Theo work order Platform | Artifact preview + lệnh tái tạo + head SHA khớp PR |
| Acceptance matrix Red Metal/combo/nội tại | QA | Không verdict trước DONE/head của owner | Matrix đã nộp, bổ sung theo amendment | Verdict exact-head độc lập khi owner DONE |
| Combat/control refinement | Dev-Gameplay | PR #195 DONE/merge + Content prototype PR | Sau khi hai gate trên xong, Lead giao riêng | PR refinement + QA PASS exact-head |
| HUD polish ĐÁNH/SKILL 1/SKILL 2/nội tại | Dev-Presentation | Content prototype PR (HUD thật để polish) | Sau Content PR, Lead giao riêng | Ảnh chụp màn hình HUD + QA PASS exact-head |
| Docs roadmap/controls/roster (tài liệu này) | Dev-Presentation | QA verdict exact-head của PR docs | DONE/BLOCKED trước 00:45+07 25/12/2026 | CI docs-sync xanh exact-head + QA PASS + merge SHA mới gọi lưu bền |

State/action nào trong bảng 4×9 chưa làm được phải bổ sung dòng
missing/blocker theo nhân vật/action vào bảng này trong PR triển
khai, kèm owner và mốc bổ sung; không ghi animation/skill đã xong
trước bằng chứng Content PR + QA PASS + merge main + SHA.

## Animation/VFX spec theo mô tả Gemini (AMEND `8039449669`, `8039618653`)

Hào chốt 23:25+07 24/12/2026: animation và VFX bám mô tả Gemini cho
cả 4 nhân vật. Hào nới/làm rõ 23:31–23:32+07 (AMEND `8039618653`,
thay tiêu chí exact-detail `8039536104` ở phần độ giống): mô tả
Gemini là **mục tiêu định hướng, gần giống cũng được**, không bắt
buộc khớp từng chi tiết nhỏ. Frame vẽ mới gần giống Gemini được chấp
nhận nếu đọc rõ action, đủ pha chính anticipation/active/recovery,
VFX đúng chất nhân vật và giữ hình tượng gốc; không FAIL chỉ vì lệch
chi tiết nhỏ. Bù lại, **mọi frame dùng trong game phải
`newly_hand_drawn`** theo hand-drawn gate ở trên: frame gốc chỉ làm
mẫu hình tượng, cấm transform frame cũ thay vẽ mới, cấm
tween/VFX che thiếu tư thế. Không redesign nhân vật để khớp VFX.
Mỗi combo/Skill 1/Skill 2/tuyệt chiêu/nội tại phải có anticipation
rõ để đọc đòn, active đúng khoảnh khắc va chạm,
recovery/follow-through có quán tính, vệt sáng/smear và tư thế nối
combo. Nội tại phải nhìn thấy đồng thời trên nhân vật/đối thủ và HUD.

Mapping nghiệm thu cho từng nhân vật/action/pha trong bảng dưới:
mô tả Gemini định hướng → frame/VFX phải vẽ →
`frame_source=newly_hand_drawn` → preview evidence → QA rule.
QA chỉ **FAIL** khi sai action, thiếu pha chính
anticipation/active/recovery, VFX sai chất nhân vật, lệch hình tượng
rõ, preview không chứng minh được action/pha/nguồn frame, hoặc frame
là transform của frame cũ thay vì newly hand-drawn. Lệch chi tiết
nhỏ so với Gemini nhưng vẫn gần giống và đọc rõ action thì ghi nhận
xét, không FAIL.

| Nhân vật/action (pha anticipation/active/recovery) | Mô tả Gemini định hướng → frame/VFX phải vẽ | Dấu hiệu nội tại trên nhân vật + HUD | `frame_source` | Preview evidence | QA rule |
| --- | --- | --- |
| Fire Knight combo 3 đòn | Chém ngang vệt lửa mỏng ngang tầm vai; chém ngược vệt lửa cong lưỡi liềm; bổ kiếm hai tay qua đầu xuống đất tạo vòng lửa nhỏ + tia than + vệt than nóng | Dấu lửa: vạch nứt đỏ cam quanh ngực/vai đối thủ; kích nổ nháy sáng + tia lửa ngắn; HUD số dấu/thời gian cháy | `newly_hand_drawn` | Preview/contact sheet game thật gắn nhãn character/action/phase/frame_source + head SHA | Near-match Gemini OK; FAIL theo QA rule ở trên |
| Fire Knight Skill 1/2, tuyệt chiêu | Lao kiếm lửa hạ trọng tâm, mũi kiếm như giáo, luồng khí nóng, phanh trượt chân; Sóng lửa cắm kiếm hai tay, làn lửa cao tầm đầu gối + cột nhiệt/khói tại gốc; Bão kiếm hỏa diệm xoay 3–4 vòng tạo lồng lửa rồi nhảy bổ cột lửa | Dấu lửa tích/kích nổ như trên | `newly_hand_drawn` | Preview/contact sheet game thật gắn nhãn character/action/phase/frame_source + head SHA | Near-match Gemini OK; FAIL theo QA rule ở trên |
| Wind Hashashin combo 4 đòn | Chém dao gọn vệt trắng bạc mảnh; chém chéo đổi tay/xoay hông; xoay 360 độ vòng quét gió mỏng; đòn 4 thu người lướt xuyên với 2–3 dư ảnh mờ chỉ khi đòn trước trúng (trượt thì dừng trước mặt, hở sườn) | Nhịp gió: luồng gió xoáy quanh cổ chân/vải quấn tay, dày dần theo tích lũy, giật tung khi bị trúng; HUD mức nhịp | `newly_hand_drawn` | Preview/contact sheet game thật gắn nhãn character/action/phase/frame_source + head SHA | Near-match Gemini OK; FAIL theo QA rule ở trên |
| Wind Hashashin Skill 1/2, tuyệt chiêu | Ảnh phong bộ gập người phóng theo hướng giữ, vệt gió xé khung hình; Lưỡi gió xoáy vung tay như ném đĩa, lưỡi gió dẹt xoay tròn, đổi hướng nhẹ theo phím giữ; Vũ điệu bão tố xuất hiện 4–5 góc chém chéo, kết thúc cột xoáy hất tung | Nhịp gió như trên | `newly_hand_drawn` | Preview/contact sheet game thật gắn nhãn character/action/phase/frame_source + head SHA | Near-match Gemini OK; FAIL theo QA rule ở trên |
| Ground Monk combo 3 đòn | Đấm thẳng đá mỏng trên mu bàn tay + xung kích tròn nhỏ; quét cẳng tay phủ đá, mảnh đá văng; nện hai tay nứt đất + sóng đá gồ ghề, chuyển giáp Quán tính đá thành chấn động | Quán tính đá: mảng đá bám vai/cẳng tay/ống quyển; chịu đòn nhẹ đá rung/bật bụi; HUD lượng giáp | `newly_hand_drawn` | Preview/contact sheet game thật gắn nhãn character/action/phase/frame_source + head SHA | Near-match Gemini OK; FAIL theo QA rule ở trên |
| Ground Monk Skill 1/2, tuyệt chiêu | Giáp đá/Quán tính đá ép tay vào ngực, vỏ đá khép quanh thân; Sóng chấn địa đấm nền tạo sóng đá nhô từng nhịp; Địa chấn sơn quyền nhảy cao nện xuống, hai cột đá lớn hai bên + chấn động sát mặt đất | Quán tính đá như trên; di chuyển không mất trắng giáp | `newly_hand_drawn` | Preview/contact sheet game thật gắn nhãn character/action/phase/frame_source + head SHA | Near-match Gemini OK; FAIL theo QA rule ở trên |
| Red Metal combo 3 đòn | Đấm piston khuỷu tay bật duỗi + tia lửa khớp; quét tay ngang xoay thân trên + tia sáng khớp vai; nện hai tay đồng thời tạo vòng bụi/nhiệt dẹt; đánh thường tiêu hao nhiệt | Nhiệt động cơ: khe tản nhiệt lưng/vai/ngực xanh/trung tính → cam → đỏ rực; HUD nhiệt/ngưỡng/quá nhiệt | `newly_hand_drawn` | Preview/contact sheet game thật gắn nhãn character/action/phase/frame_source + head SHA | Near-match Gemini OK; FAIL theo QA rule ở trên |
| Red Metal Skill 1/2, tuyệt chiêu | Phản lực xung kích phụt lửa sau lưng/bắp chân, khiên nhiệt trước vai/ngực; Tia năng lượng tay lòng bàn tay hướng trước, vòng sáng tụ năng lượng phình/rung khi giữ, nạp tia đứng yên/chậm rõ; Pháo lõi ngực hai tấm giáp ngực trượt mở lộ lõi, chùm năng lượng lớn, giật lùi khung máy | Quá nhiệt: khe tản nhiệt mở, xì khói, chuyển động khựng, hở sườn nhưng xả khói/nhiệt cự ly gần; mất phản lực/tia tới khi nguội | `newly_hand_drawn` | Preview/contact sheet game thật gắn nhãn character/action/phase/frame_source + head SHA | Near-match Gemini OK; FAIL theo QA rule ở trên |

### Preview gate animation/VFX

- Preview video/GIF/contact sheet lấy từ game thật cho từng nhân
  vật/action, gồm anticipation/active/recovery và trạng thái nội
  tại trên nhân vật + HUD, kèm head SHA và lệnh tái tạo.
- Bảng nộp kèm PR triển khai phải ghi từng nhân vật/action/pha:
  mô tả Gemini định hướng, frame/VFX đã vẽ,
  `frame_source=newly_hand_drawn` (hoặc missing/blocker), preview/
  contact sheet tương ứng gắn nhãn character/action/phase/
  frame_source, và QA verdict. Frame gốc chỉ ghi vai trò mẫu hình
  tượng, không ghi là frame dùng trong game.
- Thiếu frame/VFX/action ghi missing/blocker/mốc bổ sung cụ thể;
  không dùng ảnh tĩnh giả lập hoặc transform frame cũ để tuyên bố
  animation hoàn thành.
- QA FAIL khi sai action, thiếu pha chính
  anticipation/active/recovery, VFX sai chất nhân vật, lệch hình
  tượng rõ, nội tại không nhìn thấy trên nhân vật/HUD, preview không
  chứng minh được action/pha/nguồn frame, hoặc frame là transform
  của frame cũ. Không FAIL chỉ vì lệch chi tiết nhỏ so với Gemini
  nếu vẫn gần giống và đọc rõ action.
