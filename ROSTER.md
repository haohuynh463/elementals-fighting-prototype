# Roster

## Bản chơi thử đầu (MVP)
- Fire Knight (chierit) — người chơi
- Wind Hashashin (chierit) — máy

## Kiểm chứng license ứng viên

[Asset/Docs] kiểm tra trực tiếp trang nguồn của từng ứng viên ngày **2026-12-19**. Mục này chỉ là đề xuất tài liệu: chưa tải asset vào repo và chưa thêm nhân vật khi Lead chưa chốt. Chỗ nào trang nguồn không ghi rõ thì ghi **chưa xác minh**, không suy đoán.

Tiêu chí bộ animation yêu cầu: `idle/run/jump/roll/attack1-3/special/defend/hurt/death` (trang nguồn chierit dùng tên `1_atk/2_atk/3_atk/sp_atk/take_hit`).

### chierit — Elementals

Điều khoản ghi trên từng trang nguồn đã đọc: **CC BY 4.0**, được chỉnh sửa cho phù hợp game (kèm file Aseprite), được dùng thương mại, chỉ cần ghi credit `"chierit"` trong credits của game hoặc thêm link tới trang itch.io của tác giả; không bán lại asset. Phần **Elemental Mode là trả phí riêng và không được dùng** theo quy tắc đội.

#### Bản FREE đủ bộ animation yêu cầu

- **Ground Monk** — 14 animation FREE: idle, run, jump_up, jump_down, air_atk, 1_atk, 2_atk, 3_atk, sp_atk, meditate, roll, defend, take_hit, death.
  - Nguồn: https://chierit.itch.io/elementals-ground-monk
- **Metal Bladekeeper** — 14 animation FREE: idle, run, jump, air_atk, roll, projectile, trap, 1_atk, 2_atk, 3_atk, sp_atk, defend, take_hit, death.
  - Nguồn: https://chierit.itch.io/elementals-metal-bladekeeper
- **Crystal Mauler** — 12 animation FREE: idle, run, jump, air_atk, roll, 1_atk, 2_atk, 3_atk, sp_atk, defend, take_hit, death.
  - Nguồn: https://chierit.itch.io/elementals-crystal-mauler
- **Leaf Ranger** — 13 animation FREE: idle, run, jump, air_atk, roll, slide, 1_atk, 2_atk, 3_atk, sp_atk, defend, take_hit, death; một số đòn kèm projectile/effect ở thư mục riêng.
  - Nguồn: https://chierit.itch.io/elementals-leaf-ranger

#### Bản FREE chưa đủ đúng tên bộ animation yêu cầu

- **Water Priestess** — 15 animation FREE: idle, walk, surf, jump_up, jump_down, air_atk, tumble, 1_atk, 2_atk, 3_atk, sp_atk, heal, defend, take_hit, death.
  - Nguồn: https://chierit.itch.io/elementals-water-priestess
  - Trang nguồn không liệt kê `run` và `roll`; việc map `walk/surf` thành run và `tumble` thành roll là **chưa xác minh** về cảm giác chuyển động, cần Lead/QA quyết định nếu muốn chọn nhân vật này.

#### Không đủ điều kiện theo quy tắc không dùng asset trả phí

Các trang dưới đây vẫn ghi điều khoản CC BY 4.0 như trên, nhưng bộ animation gốc được ghi giá bán (chưa kể Elemental Mode trả phí thêm), nên không đề xuất dùng khi đội chưa mua:

- **Lightning Ronin** — trang nguồn ghi 15 animation ($4.99).
  - Nguồn: https://chierit.itch.io/elementals-lightning-ronin
- **Light Valkyrie** — trang nguồn ghi 25 animation ($10.00).
  - Nguồn: https://chierit.itch.io/elementals-light-valkyrie
- **Shadow Stalker** — trang nguồn ghi 24 animation ($10.00), pixel height 42px, canvas 288x128.
  - Nguồn: https://chierit.itch.io/elementals-shadow-stalker

### xzany / Mattz Art

Tài khoản itch.io là `xzany`, tên tác giả hiển thị trên trang nguồn là **Mattz Art**. Điều khoản ghi trên cả hai trang đã đọc: được dùng trong mọi dự án game cá nhân hoặc thương mại; **không bán lại hoặc phân phối lại dưới dạng game asset** (asset phải là một phần của dự án); credit không bắt buộc nhưng được trân trọng; được chỉnh sửa cho phù hợp nhu cầu; không được biến asset thành NFT. Phần mô tả trang nguồn đã đọc không ghi giá tải, nên giá/trạng thái tải miễn phí là **chưa xác minh từ văn bản trang nguồn**.

- **Samurai** — 19 animation gồm idle, run, jump, attack 1-3, air attack, special attack, defend, hurt, death, dash, throw, walk, wall jump/contact/slide, climbing, healing. Không liệt kê `roll` (có `dash` thay thế). Sprite size 32x32px, canvas 96x96px.
  - Nguồn: https://xzany.itch.io/samurai-2d-pixel-art
- **Knight** (trước đây được nhắc là Free Knight) — animation gồm idle, run, walk, block, attack 1-3, hurt, jump, death, roll, wall slide, ground slide, heal, thrust attack, buff sword và bản buffed sword tương ứng. Không liệt kê riêng `special` hoặc air attack. Sprite size 32x35px, canvas 112x96px.
  - Nguồn: https://xzany.itch.io/free-knight-2d-pixel-art

Cả hai có sprite/canvas nhỏ hơn hẳn chuẩn nhân vật Elementals đang dùng (Fire Knight/Wind Hashashin cùng canvas 288x128 theo đo đạc ở Issue #8), nên tỉ lệ pixel chi tiết không cùng chuẩn; phóng to sẽ khác độ chi tiết. Không đề xuất làm nhân vật tiếp theo.

### CreativeKind — NightBorne Warrior

- Nguồn: https://creativekind.itch.io/nightborne-warrior
- Trang nguồn ghi là bản Free. Trong bình luận trên trang nguồn, tác giả xác nhận được dùng trong dự án free và thương mại, được chỉnh sửa cho phù hợp nhu cầu; một bình luận khác của tác giả nói animation miễn phí sử dụng, không yêu cầu gì.
- Tuy nhiên, phần văn bản trang nguồn đã đọc **không có mục license chuẩn** và **không liệt kê danh sách animation**, nên license chuẩn và bộ animation đầy đủ là **chưa xác minh**. Bình luận trên trang cho thấy asset thiếu jump; cũng có ý kiến trong bình luận về nguồn gốc thiết kế (reskin) — ý kiến này **chưa xác minh**, nhưng cần kiểm tra kỹ trước khi phát hành thương mại.
- Không đề xuất làm nhân vật tiếp theo vì chưa đủ bằng chứng license/animation và rủi ro nguồn gốc thiết kế chưa rõ.

## Đề xuất nhân vật tiếp theo: Ground Monk (chierit)

[Asset/Docs] đề xuất **Ground Monk** là nhân vật tiếp theo nên thêm, chờ Lead chốt trước khi tải asset/tích hợp:

1. **Đủ bộ animation FREE** đúng tiêu chí: idle/run/jump/roll/attack1-3/special/defend/hurt/death, cộng thêm air_atk và meditate.
2. **Cùng series Elementals của chierit** với Fire Knight/Wind Hashashin nên cùng phong cách pixel chi tiết. Trang nguồn Ground Monk không ghi canvas/pixel height, nên tỉ lệ chính xác là **chưa xác minh bằng file thật**; khi Lead chốt, bước đầu tiên của lát tích hợp phải là đo canvas và bbox idle so với Fire Knight/Wind Hashashin trước khi cân bằng gameplay.
3. **License rõ ràng nhất trong các ứng viên**: CC BY 4.0 ghi trực tiếp trên trang nguồn, dùng thương mại được, chỉ cần credit "chierit", không bán lại; chỉ dùng bản FREE, không dùng Elemental Mode trả phí.
4. **Ít cơ chế phụ phải thêm nhất** trong nhóm đủ bộ: Metal Bladekeeper kéo theo projectile/trap, Leaf Ranger kéo theo projectile/beam tầm xa; Ground Monk là cận chiến, khớp khung điều khiển hiện tại. Crystal Mauler là lựa chọn dự phòng thứ hai (12 animation FREE đủ bộ, cùng series).

Water Priestess sẽ hoàn thiện bộ bốn nguyên tố gốc (Ground/Wind/Water/Fire) về mặt chủ đề, nhưng thiếu `run`/`roll` đúng tên nên xếp sau Ground Monk theo tiêu chí animation đã chốt.

## Nguyên tắc
Ưu tiên asset miễn phí có sẵn, tôn trọng license/credit, không tự vẽ khi đã có bản phù hợp. Chỉ thêm nhân vật khi animation đủ bộ (idle/run/jump/roll/attack1-3/special/defend/hurt/death) và cùng tỉ lệ pixel chi tiết.
