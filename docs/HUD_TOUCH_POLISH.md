# HUD + nút cảm ứng — đặc tả trạng thái và kiểm thử (roster / Red Metal)

> Trạng thái: **đặc tả, chưa tuyên bố đã triển khai**. Tài liệu này được
> viết theo ASSIGN Lead `8057358100` (Issue #141, event
> `presentation-red-metal-hud-touch-spec-20261225-1240`) để phần
> HUD/nút cảm ứng làm được độc lập bằng docs trong lúc PR #200
> (Character/Content, Red Metal prototype) đang mở. Tài liệu này
> **không** sửa `scripts/main.gd`, không sửa code/asset PR #200 và
> không tuyên bố HUD đã tích hợp. Chỉ gọi là đã triển khai khi có PR
> tích hợp của Dev-Presentation sau PR #200 + ảnh chụp màn hình game
> thật + QA PASS exact-head + Lead merge `main` kèm SHA.
>
> Nguồn sự thật liên quan: mapping điều khiển, combo, cooldown/nhiệt
> và HUD nội tại ở `docs/CONTROLS.md`; skill/nội tại/animation từng
> nhân vật ở `docs/ROSTER_ANIMATION_SKILLS.md`. Tài liệu này không
> định nghĩa lại các rule đó; nó đặc tả **lớp trình bày HUD/cảm ứng**
> (trạng thái nút, vùng chạm, bố cục, phản hồi, test matrix) và chỉ
> pointer về hai tài liệu trên. Hằng số gameplay (cooldown, chi phí
> tài nguyên, ngưỡng nhiệt, cửa sổ combo, sát thương) do owner
> Character/Content khai báo trong DONE/PR triển khai; tài liệu này
> dùng tên ký hiệu (`cooldown_s`, `heat_max`, …) và **không bịa số
> gameplay chưa chốt**. Số đo trình bày (kích thước vùng chạm, khoảng
> cách) là mục tiêu đặc tả để QA đo trên bản tích hợp, ghi rõ là
> `spec_target`, không phải bằng chứng đã đạt.

## Phạm vi và cổng tích hợp

| Mục | Nội dung |
| --- | --- |
| Trong phạm vi đặc tả | Nút ĐÁNH / SKILL 1 / SKILL 2 / TUYỆT CHIÊU; thanh máu/nộ/nhiệt; HUD nội tại bốn nhân vật; trạng thái cooldown/tài nguyên/quá nhiệt/nạp tia; vùng chạm, chống bấm nhầm, bố cục điện thoại/PC; phản hồi khi chiêu chưa sẵn sàng; acceptance/test matrix |
| Ngoài phạm vi | Rule gameplay, hằng số cân bằng, animation/frame, asset, AI, sửa PR #200 |
| Owner tích hợp | Dev-Presentation (UI/HUD/nút cảm ứng) sau khi PR #200 merge hoặc Lead giao slice tích hợp riêng không tranh `scripts/main.gd` |
| Owner hằng số | Character/Content khai báo cooldown/tài nguyên/nhiệt/cửa sổ combo; Dev-Presentation không tự chốt số gameplay |
| Evidence gate tích hợp | Ảnh chụp màn hình chọn nhân vật + trận đấu (điện thoại và PC), preview/contact sheet trạng thái HUD, QA verdict exact-head |

## Nguyên tắc trình bày (HUD-0)

- **HUD-0.1 Không chỉ dùng màu:** mọi trạng thái quan trọng phải đọc
  được bằng ít nhất hai kênh: màu + (icon, nhãn chữ, vòng quét
  cooldown, số đếm ngược, hoặc độ mờ). Người chơi không phân biệt
  được màu vẫn phải biết chiêu sẵn sàng hay chưa.
- **HUD-0.2 Trạng thái trên nút và trên nhân vật khớp nhau:** nội tại
  hiện đồng thời trên HUD và trên nhân vật/đối thủ theo
  `docs/ROSTER_ANIMATION_SKILLS.md` (Dấu lửa nứt đỏ cam, Nhịp gió
  quanh cổ chân, Quán tính đá mảng đá bám thân, Nhiệt động cơ khe
  tản nhiệt đổi màu/xì khói). HUD và nhân vật lệch trạng thái là
  QA FAIL.
- **HUD-0.3 Không che nhân vật:** HUD/nút không che vùng sân đấu
  trung tâm nơi hai nhân vật giao tranh; nút cảm ứng nằm ở hai góc
  dưới, thanh trạng thái ở cạnh trên.
- **HUD-0.4 Nhãn hiện hành:** ĐÁNH / SKILL 1 / SKILL 2 / TUYỆT CHIÊU
  theo `docs/CONTROLS.md`; không còn nhãn Đánh 1/2/3 hay
  Attack 1/2/3 làm điều khiển hiện hành.

## Bảng trạng thái nút hành động (HUD-1)

Mỗi nút hành động ở đúng một trạng thái tại một thời điểm. Thứ tự ưu
tiên khi nhiều điều kiện cùng đúng: `locked_overheat` >
`charging` > `active` > `cooldown` > `insufficient_resource` >
`ready`. Trạng thái phải cập nhật trong cùng frame khi điều kiện
thay đổi (không trễ một nhịp hiển thị).

| Trạng thái | Điều kiện vào | Hiển thị trên nút | Bấm vào thì |
| --- | --- | --- | --- |
| `ready` | Hết cooldown, đủ tài nguyên, không bị khóa | Sáng đầy, viền/nhãn rõ, không lớp mờ | Kích hoạt chiêu đúng một lần, trừ tài nguyên đúng một lần |
| `active` | Chiêu đang thực thi (anticipation/active/recovery) | Nhấn xuống/đổi sáng, icon chiêu nổi bật | Không kích hoạt lại; chỉ nhận input đệm nếu rule combo/owner cho phép (ghi rõ trong PR tích hợp) |
| `cooldown` | Đang hồi chiêu sau khi dùng | Lớp quét (sweep) phủ phần còn lại + số giây còn lại làm tròn lên (hiển thị tối thiểu 0.1s khi < 1s nếu owner khai báo), nút mờ | Không kích hoạt, không trừ tài nguyên, phản hồi "chưa sẵn sàng" (HUD-5) |
| `insufficient_resource` | Hết cooldown nhưng thiếu nộ/tài nguyên/điều kiện nội tại | Mờ + icon tài nguyên thiếu nhấp nháy khi bấm, nhãn chi phí hiện rõ | Không kích hoạt, không trừ tài nguyên, thanh tài nguyên tương ứng nhấp nháy |
| `locked_overheat` | Red Metal quá nhiệt (chỉ SKILL 1/SKILL 2/TUYỆT CHIÊU) | Khóa rõ ràng: icon khóa/nhiệt + màu đỏ + nhãn "QUÁ NHIỆT" hoặc icon tương đương, khác hẳn `cooldown` | Không kích hoạt, không trừ tài nguyên; phản hồi riêng quá nhiệt (HUD-5), không giống phản hồi cooldown |
| `charging` | Red Metal SKILL 2 đang nạp tia | Vòng/ thanh nạp đầy dần quanh nút + nhân vật đứng yên/chậm rõ | Theo rule owner: thả/bấm lại để bắn hay tự bắn khi đầy phải ghi rõ trong PR tích hợp; HUD hiện tiến độ nạp liên tục |
| `ultimate_ready` | Đủ nộ cho tuyệt chiêu | Nút TUYỆT CHIÊU phát sáng/nhịp sáng + nhãn sẵn sàng, khác `ready` thường | Kích hoạt tuyệt chiêu, trừ nộ đúng một lần |

Nút ĐÁNH thêm trạng thái combo:

| Trạng thái combo | Hiển thị |
| --- | --- |
| Ngoài chuỗi | Nút ĐÁNH ở `ready`, không chỉ báo stage |
| Trong cửa sổ combo, stage `i/N` | Chỉ báo stage `i/N` trên hoặc cạnh nút ĐÁNH (N = 3/4/3/3 theo nhân vật, `docs/CONTROLS.md`), thanh/vòng cửa sổ combo cạn dần |
| Đòn cuối vừa ra | Chỉ báo stage đầy `N/N` rồi tắt khi cửa sổ đóng/reset |
| Reset (hết cửa sổ, bị ngắt, lăn, nhảy, dùng skill/tuyệt chiêu) | Chỉ báo stage tắt ngay, về ngoài chuỗi; không giữ stage cũ |

## Thanh trạng thái và nội tại (HUD-2)

Cả hai phía (người chơi và CPU/đối thủ) đều hiện đủ để QA đọc được
lúc kích hoạt, duy trì và hết hiệu lực/reset. Thiếu một phía là
QA FAIL theo `docs/CONTROLS.md` mục "HUD trạng thái nội tại".

| Phần tử | Hiển thị bắt buộc | Ghi chú |
| --- | --- | --- |
| Máu | Thanh máu + phần máu vừa mất (chip damage) tan dần nếu hệ hỗ trợ | Không che nhân vật; hai phía đối xứng |
| Nộ (tuyệt chiêu) | Thanh nộ + mốc đủ tuyệt chiêu; đầy thì nút TUYỆT CHIÊU vào `ultimate_ready` | Bấm khi chưa đủ nộ: không kích hoạt (HUD-5) |
| Nhiệt (chỉ Red Metal) | Thanh nhiệt + vạch ngưỡng quá nhiệt + vùng cảnh báo trước ngưỡng; khi quá nhiệt hiện trạng thái nguội (thanh giảm + nhãn/icon nguội) | Ngưỡng `heat_max`, tốc độ nguội do owner khai báo |
| Cooldown skill | Trên chính nút SKILL 1/SKILL 2 (HUD-1), không chỉ ở thanh riêng | Số giây còn lại đọc được ở kích thước điện thoại |

Nội tại bốn nhân vật trên HUD (rule chi tiết ở
`docs/ROSTER_ANIMATION_SKILLS.md` mục "Nội tại từng nhân vật"):

| Nhân vật | Nội tại | HUD phải hiện | Trên nhân vật/đối thủ |
| --- | --- | --- | --- |
| Fire Knight | Dấu lửa | Số dấu cháy trên đối thủ và/hoặc thời gian cháy còn lại; dấu sắp hết hạn phải phân biệt được | Vạch nứt đỏ cam quanh ngực/vai đối thủ; kích nổ nháy sáng + tia lửa |
| Wind Hashashin | Nhịp gió | Mức nhịp hiện tại + hiệu lực còn lại (tốc độ/hồi Skill 1); mất nhịp khi bị trúng hiện ngay | Luồng gió xoáy quanh cổ chân/vải quấn tay, dày dần theo tích lũy |
| Ground Monk | Quán tính đá | Lượng giáp đá hiện có; tăng khi đứng/đỡ, giảm khi chuyển hoá/tiêu hao; di chuyển không về 0 | Mảng đá bám vai/cẳng tay/ống quyển; chịu đòn đá rung/bật bụi |
| Red Metal | Nhiệt động cơ | Nhiệt hiện tại, ngưỡng quá nhiệt, trạng thái nguội/khóa phản lực-tia | Khe tản nhiệt xanh/trung tính → cam → đỏ rực; quá nhiệt mở khe, xì khói |

## Red Metal: trạng thái riêng (HUD-3)

| Tình huống | SKILL 1 (lướt phản lực) | SKILL 2 (tia tay) | TUYỆT CHIÊU (tia ngực) | ĐÁNH |
| --- | --- | --- | --- | --- |
| Nhiệt bình thường, đủ điều kiện | `ready` | `ready` | `ready`/`ultimate_ready` theo nộ | `ready`, tiêu hao nhiệt khi trúng/theo rule owner |
| Đang nạp tia | Theo rule owner (ghi rõ có hủy nạp được không) | `charging`, tiến độ nạp hiện liên tục, nhân vật đứng yên/chậm rõ | Theo rule owner | Theo rule owner |
| Quá nhiệt | `locked_overheat` | `locked_overheat` | `locked_overheat` | Vẫn `ready` (đánh thường dùng được khi quá nhiệt) |
| Đang nguội, chưa dưới ngưỡng mở khóa | `locked_overheat` + chỉ báo nguội | `locked_overheat` + chỉ báo nguội | `locked_overheat` + chỉ báo nguội | `ready` |
| Nguội xong | Về `ready`/`cooldown` theo cooldown còn lại, chuyển trạng thái rõ một lần | Như SKILL 1 | Như SKILL 1 | `ready` |

- Thanh nhiệt phải cho thấy **sắp** quá nhiệt trước khi khóa (vùng
  cảnh báo + đổi màu khe tản nhiệt), không khóa bất ngờ không báo.
- Khi quá nhiệt, HUD hiện rõ đánh thường là đường xả nhiệt còn dùng
  được (nút ĐÁNH sáng bình thường trong khi ba nút skill bị khóa).
- Skill 1 dùng được cả mặt đất và trên không theo
  `docs/CONTROLS.md`; HUD không đổi nhãn nút theo trạng thái trên
  không/mặt đất.

## Vùng chạm và chống bấm nhầm (HUD-4)

Mục tiêu trình bày (`spec_target`, QA đo trên bản tích hợp; không
phải hằng số gameplay):

| ID | Yêu cầu |
| --- | --- |
| HUD-4.1 | Vùng chạm hiệu dụng của mỗi nút hành động/di chuyển tối thiểu 48dp tương đương (quy đổi theo mật độ màn hình; trên PC cửa sổ nhỏ vẫn giữ tỉ lệ tối thiểu theo cạnh ngắn của viewport, ghi số đo thật trong PR tích hợp) |
| HUD-4.2 | Khoảng hở giữa hai vùng chạm kề nhau tối thiểu 8dp tương đương; vùng chạm không chồng lấn nhau; nếu chồng lấn do co giãn, nút hành động ưu tiên trên nút di chuyển và phải ghi rõ |
| HUD-4.3 | Đa chạm đồng thời: giữ nút di chuyển + bấm ĐÁNH/SKILL cùng lúc phải nhận cả hai; thả một ngón không hủy ngón còn lại |
| HUD-4.4 | Trượt ngón ra khỏi nút trước khi thả: hủy kích hoạt của nút đó (trừ nút giữ-để-nạp SKILL 2 Red Metal theo rule owner); trượt vào nút khác không tự kích hoạt nút mới |
| HUD-4.5 | Chạm hủy (touch cancel / mất focus / mở menu pause): mọi nút về trạng thái không nhấn, không kẹt trạng thái `active`, không tự kích hoạt chiêu khi quay lại |
| HUD-4.6 | Bấm nhanh lặp lại (combo ĐÁNH): mỗi lần chạm hợp lệ trong cửa sổ combo nối đúng một đòn; chạm thừa sau đòn cuối không kẹt trạng thái, không nối đòn ngoài số đã chốt |
| HUD-4.7 | Nút không sẵn sàng vẫn nhận chạm để phản hồi "chưa sẵn sàng" (HUD-5), nhưng không kích hoạt chiêu và không trừ tài nguyên |
| HUD-4.8 | Vùng chạm nằm trong safe area (tránh tai thỏ/thanh điều hướng); không nút nào bị cắt ở tỉ lệ màn hình điện thoại phổ biến và cửa sổ PC thu nhỏ |

## Phản hồi khi chiêu chưa sẵn sàng (HUD-5)

| Nguyên nhân | Phản hồi tối thiểu | Cấm |
| --- | --- | --- |
| Đang cooldown | Nút rung/lắc nhẹ hoặc nháy viền + số giây còn lại nổi bật một nhịp | Trừ tài nguyên, kích hoạt chiêu, reset cooldown |
| Thiếu nộ/tài nguyên | Thanh nộ/tài nguyên nhấp nháy + nhãn chi phí nổi bật | Trừ một phần tài nguyên |
| Quá nhiệt (Red Metal) | Icon khóa/nhiệt nháy + thanh nhiệt nổi bật; khác rõ phản hồi cooldown | Hiện như cooldown thường khiến người chơi tưởng sắp dùng được |
| Đang nạp tia / đang active | Tiến độ nạp/trạng thái active giữ nguyên, không phản hồi lỗi | Hủy nạp ngoài rule owner |
| Ngoài điều kiện khác (bị ngắt, đang lăn/nhảy theo rule) | Theo rule owner khai báo; HUD không hiện `ready` giả | Hiện `ready` nhưng bấm không có tác dụng và không phản hồi |

Âm thanh/rung (haptic) là tùy chọn bổ trợ nếu nền tảng hỗ trợ; không
thay thế phản hồi thị giác và không bắt buộc cho QA PASS.

## Bố cục điện thoại / PC (HUD-6)

| Khía cạnh | Điện thoại (ngang) | PC |
| --- | --- | --- |
| Nút di chuyển/nhảy/đỡ-lăn | Góc dưới trái | Hiện nút cảm ứng như điện thoại khi dùng chuột/chạm; bàn phím `A`/`D` + phím nhảy/đỡ-lăn hiện hành vẫn dùng song song |
| Nút ĐÁNH/SKILL 1/SKILL 2/TUYỆT CHIÊU | Góc dưới phải, ĐÁNH lớn nhất/gần ngón cái nhất, TUYỆT CHIÊU tách khỏi cụm để tránh bấm nhầm | Cùng bố cục; phím `J`/`K`/`L`/`U` hiện trong nhãn phụ/help theo `docs/CONTROLS.md` |
| Thanh máu/nộ/nhiệt/nội tại | Cạnh trên, hai phía đối xứng, không che nhân vật | Như điện thoại, co giãn theo viewport |
| Co giãn | Theo cạnh ngắn viewport + safe area; chữ số cooldown đọc được ở máy nhỏ | Cửa sổ thu nhỏ không làm nút chồng lấn/che sân; tỉ lệ khung hình khác nhau không cắt nút |
| Chuột | Không áp dụng | Click chuột vào nút cảm ứng hoạt động như chạm một ngón; hover không kích hoạt chiêu |

Tùy chọn gương bố cục trái/phải (thuận tay trái) là đề xuất
`PROPOSED`, chưa chốt; chỉ làm khi Lead/Hào duyệt, không tự thêm vào
phạm vi tích hợp đầu tiên.

## Acceptance / test matrix (HUD-7)

Mỗi dòng kiểm chứng trên bản tích hợp bằng game thật (ảnh chụp màn
hình/video/contact sheet gắn nhãn character/action/phase + head
SHA), cả bàn phím và cảm ứng khi áp dụng. Hằng số so sánh là số owner
khai báo, QA không kiểm theo số tự đoán.

| ID | Setup | Hành động | Kỳ vọng HUD/nút |
| --- | --- | --- | --- |
| HUD-T01 | Vào trận, mọi chiêu sẵn sàng | Không bấm | ĐÁNH/SKILL 1/SKILL 2 `ready`; TUYỆT CHIÊU chưa `ultimate_ready` nếu chưa đủ nộ; nhãn đúng ĐÁNH/SKILL 1/SKILL 2/TUYỆT CHIÊU |
| HUD-T02 | Combo từng nhân vật (3/4/3/3) | Bấm ĐÁNH lặp trong cửa sổ | Chỉ báo stage `i/N` tăng đúng thứ tự, cửa sổ cạn dần, đòn cuối `N/N` rồi tắt |
| HUD-T03 | Đang giữa chuỗi combo | Ngừng bấm hết cửa sổ / bị ngắt / lăn / nhảy / dùng skill | Stage reset về ngoài chuỗi ngay; bấm ĐÁNH lại bắt đầu đòn 1 |
| HUD-T04 | Skill 1 vừa dùng | Bấm SKILL 1 khi đang cooldown | Không kích hoạt, không trừ tài nguyên, sweep + số giây còn lại, phản hồi chưa sẵn sàng |
| HUD-T05 | Skill 2 vừa dùng | Bấm SKILL 2 khi đang cooldown | Như HUD-T04 cho SKILL 2, cooldown hai skill độc lập |
| HUD-T06 | Chưa đủ nộ | Bấm TUYỆT CHIÊU (`U` và chạm) | Không kích hoạt, thanh nộ nhấp nháy, nộ không bị trừ |
| HUD-T07 | Đủ nộ | Bấm TUYỆT CHIÊU | `ultimate_ready` trước khi bấm; kích hoạt một lần, nộ trừ đúng một lần |
| HUD-T08 | Fire Knight tích Dấu lửa | Đánh/skill trúng, chờ hết hạn, kích nổ | HUD số dấu/thời gian cháy khớp trên đối thủ; hết hạn/kích nổ cập nhật ngay |
| HUD-T09 | Wind Hashashin tích Nhịp gió | Đánh trúng/lướt, bị trúng, chờ giảm | HUD mức nhịp + hiệu lực còn lại; bị trúng mất một phần nhịp hiện ngay |
| HUD-T10 | Ground Monk tích Quán tính đá | Đứng/đỡ, di chuyển, đòn cuối/Skill 1/Skill 2 | HUD giáp tăng/giảm đúng rule; di chuyển không về 0 |
| HUD-T11 | Red Metal nhiệt tăng dần | Skill 1/Skill 2/tuyệt chiêu, rồi đánh thường | Thanh nhiệt tăng khi dùng skill, giảm khi đánh thường xả nhiệt; vùng cảnh báo trước ngưỡng hiện rõ |
| HUD-T12 | Red Metal quá nhiệt | Bấm SKILL 1/SKILL 2/TUYỆT CHIÊU, rồi ĐÁNH | Ba nút skill `locked_overheat` + phản hồi quá nhiệt riêng; ĐÁNH vẫn dùng được |
| HUD-T13 | Red Metal đang nguội | Chờ tới dưới ngưỡng mở khóa | Chỉ báo nguội liên tục; mở khóa chuyển trạng thái rõ một lần, không nhấp nháy khóa/mở |
| HUD-T14 | Red Metal Skill 2 | Giữ/bấm nạp tia theo rule owner | `charging` + tiến độ nạp; nhân vật đứng yên/chậm rõ; bắn/hủy đúng rule owner |
| HUD-T15 | Điện thoại, đa chạm | Giữ di chuyển + bấm ĐÁNH, rồi SKILL 1 | Cả hai input nhận đồng thời; thả một ngón không hủy ngón còn lại |
| HUD-T16 | Chạm nút hành động | Trượt ngón ra ngoài rồi thả; trượt sang nút khác | Không kích hoạt nút đầu, không tự kích hoạt nút mới (trừ nạp tia theo rule owner) |
| HUD-T17 | Đang giữ nút | Touch cancel / pause / mất focus rồi quay lại | Không kẹt `active`, không tự kích hoạt chiêu |
| HUD-T18 | Bố cục điện thoại + PC thu nhỏ | Chụp màn hình chọn nhân vật và trận đấu | Nút trong safe area, không chồng lấn, không che nhân vật, số cooldown đọc được; vùng chạm/khoảng hở đạt HUD-4.1/HUD-4.2 hoặc ghi số đo + lý do |
| HUD-T19 | Bàn phím PC | `A`/`D`, `J`/`K`/`L`/`U`, phím nhảy/đỡ-lăn | Hành vi và trạng thái HUD khớp chạm; help/nhãn phím đúng `docs/CONTROLS.md` |
| HUD-T20 | Nội tại hai phía | Kích hoạt/duy trì/hết hiệu lực nội tại cả người chơi và CPU | HUD hai phía cập nhật đủ ba giai đoạn; lệch HUD-nhân vật là FAIL |

## Mapping tới tài liệu hiện có

| Nội dung đặc tả này | Nguồn rule đã chốt | Quan hệ |
| --- | --- | --- |
| Nhãn nút, mapping phím/chạm, combo 3/4/3/3, reset combo | `docs/CONTROLS.md` mục "Mapping bàn phím / cảm ứng", "Combo đánh thường" | Pointer, không định nghĩa lại |
| Cooldown/tài nguyên, nhiệt/quá nhiệt, nạp tia đứng yên | `docs/CONTROLS.md` mục "Skill 1 / Skill 2: cooldown, tài nguyên, nhiệt" | HUD-1/HUD-3 đặc tả hiển thị của các rule này |
| HUD nội tại bốn nhân vật | `docs/CONTROLS.md` mục "HUD trạng thái nội tại"; `docs/ROSTER_ANIMATION_SKILLS.md` mục "Nội tại từng nhân vật" | HUD-2 bổ sung phía hiển thị hai phía + trên nhân vật |
| Skill identity, animation/VFX nội tại trên nhân vật | `docs/ROSTER_ANIMATION_SKILLS.md` mục "Skill identity", "Animation/VFX spec" | HUD-0.2/HUD-2 đối chiếu khớp HUD-nhân vật |
| Preview/evidence game thật | `docs/CONTROLS.md` mục "Preview acceptance"; `docs/ROSTER_ANIMATION_SKILLS.md` mục "Preview gate" | HUD-7 dùng cùng chuẩn evidence |
| HUD polish chờ tích hợp | `docs/ROSTER_ANIMATION_SKILLS.md` bảng "Missing / blocker" (HUD polish, Dev-Presentation, blocked by Content prototype PR) | Tài liệu này là phần đặc tả độc lập; tích hợp vẫn chờ PR #200/Lead giao slice |

Đối chiếu khoảng trống: `docs/CONTROLS.md` và
`docs/ROSTER_ANIMATION_SKILLS.md` đã chốt mapping, combo, cooldown/
nhiệt dạng rule và bảng HUD nội tại, nhưng chưa có bảng trạng thái
nút máy kiểm tra được, vùng chạm/chống bấm nhầm, bố cục điện
thoại/PC, phản hồi chưa sẵn sàng theo nguyên nhân, hay test matrix
HUD theo ID. Đó là phần tài liệu này bổ sung; không tạo rule gameplay
mới và không trùng lặp định nghĩa skill/nội tại.

## Trạng thái tích hợp Dev-Presentation (Issue #141, event `presentation-hud-touch-implementation-20261225-1353`)

Slice HUD/nút cảm ứng của Dev-Presentation thêm module trình bày
`scripts/presentation/hud_touch.gd` và wiring tối thiểu trong
`scripts/main.gd`:

- Nút cảm ứng đổi nhãn thành ĐÁNH (`J`) / SKILL 1 (`K`) / SKILL 2
  (`L`) / TUYỆT CHIÊU (`U`), bố cục góc dưới phải với ĐÁNH rộng nhất
  và TUYỆT CHIÊU tách phía trên cụm; nút di chuyển/nhảy/đỡ/lăn ở
  góc dưới trái. Vùng chạm thiết kế tối thiểu 96×56 px ở viewport
  1280×720, khoảng hở tối thiểu 12 px.
- Trạng thái nút theo thứ tự ưu tiên HUD-1 đọc từ fighter state:
  `locked_overheat` > `charging` > `active` (kèm giây còn lại) >
  `cooldown` (overlay + giây, khi gameplay cung cấp `cooldowns`) >
  `insufficient_resource` > `ready`/`ultimate_ready`. TUYỆT CHIÊU
  hiện nộ hiện tại/50 khi chưa đủ và `SẴN SÀNG` khi đủ; bấm khi chưa
  đủ nộ không kích hoạt, không trừ nộ, không tự đổi thành đòn khác,
  chỉ nháy nút + thanh nộ (HUD-5).
- Chỉ báo chuỗi ĐÁNH `stage/max` (Fire 3, Wind 4, Ground 3, Red
  Metal 4 theo thiết kế mix amend `8059013267`) ưu tiên field
  gameplay `combo_stage` khi có; trên main hiện tại chưa có combo
  gameplay nên chỉ báo đếm lần kích hoạt ĐÁNH liên tiếp trong cửa sổ
  trình bày và reset khi dùng skill/lăn/nhảy/trúng đòn/hết cửa sổ.
  Chỉ báo này không đổi đòn, sát thương hay cân bằng.
- HUD nội tại hai phía hiện tên nội tại; khi gameplay cung cấp field
  (`fire_marks`, `wind_rhythm`, `stone_armor`, `arc_charge`, `heat`,
  `overheated`, `charging`) HUD hiện số thật, gồm Arc Charge
  `[####] n/4`, thanh nhiệt và nhãn QUÁ NHIỆT/CHARGED cho Red Metal.
  Trên main hiện tại ba nhân vật chưa có state nội tại gameplay nên
  HUD hiện `—` thay vì bịa số; Red Metal chưa có trong roster main
  (PR #200 đang mở và chạm `scripts/main.gd`, rủi ro conflict khi
  merge hai PR cần Lead/QA xử lý theo thứ tự merge).
- Trượt ngón khỏi nút di chuyển/đỡ hủy trạng thái giữ; mất focus cửa
  sổ xóa mọi nút đang giữ (HUD-4.4/HUD-4.5). Đa chạm đồng thời dựa
  vào `Button.button_down/button_up` từng nút của Godot.
- Kiểm chứng slice: `[HUD_TOUCH_SELFTEST] PASS` (state priority,
  combo max, Arc/heat, charging), Godot 4.3 headless import/run,
  screenshot chọn nhân vật + trận đấu điện thoại/PC trong PR/DONE.
  Các dòng HUD-T08..HUD-T14 (nội tại/nhiệt/nạp tia thật) vẫn gated
  bởi gameplay state của Character/Content/Dev-Gameplay; slice này
  không tuyên bố các dòng đó đã đạt trên main hiện tại.

## Điểm chưa rõ / chờ owner khai báo

| # | Điểm chưa rõ | Owner chốt | Ảnh hưởng HUD |
| --- | --- | --- | --- |
| 1 | Hằng số cooldown/chi phí/nộ/nhiệt/ngưỡng quá nhiệt/tốc độ nguội/cửa sổ combo từng nhân vật | Character/Content trong DONE/PR triển khai | Số hiển thị đếm ngược, vùng cảnh báo nhiệt, độ dài cửa sổ combo |
| 2 | SKILL 2 Red Metal: giữ để nạp rồi thả bắn, bấm một lần tự nạp, hay hủy nạp được không | Character/Content + Lead nếu đổi cảm giác điều khiển | Trạng thái `charging`, HUD-4.4, HUD-T14 |
| 3 | Input đệm (buffer) khi bấm sớm trong recovery/cooldown | Dev-Gameplay/Character/Content theo rule combo | Trạng thái `active`/`cooldown` có nhận đệm hay không |
| 4 | Phím nhảy/đỡ-lăn cụ thể và hệ hiện tại hỗ trợ đỡ, lăn hay cả hai | Character/Content khai báo; thiếu thì ghi missing/blocker ở `docs/ROSTER_ANIMATION_SKILLS.md` | Nhãn nút NHẢY/ĐỠ/LĂN và help PC |
| 5 | Gương bố cục thuận tay trái | Lead/Hào duyệt (`PROPOSED`) | HUD-6, chỉ làm khi được duyệt |
| 6 | Âm thanh/rung phản hồi chưa sẵn sàng | Dev-Presentation khi tích hợp, theo hỗ trợ nền tảng | HUD-5 tùy chọn, không chặn QA |

Không điểm nào trong bảng trên chặn việc viết đặc tả này; chúng chặn
tuyên bố **đã tích hợp/đạt** cho tới khi owner khai báo và QA kiểm
chứng exact-head trên bản tích hợp.
