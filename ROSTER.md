# Roster

## Bản chơi thử đầu (MVP)
- Fire Knight (chierit) — chọn được
- Wind Hashashin (chierit) — chọn được
- Ground Monk (chierit) — chọn được
- Rion "Lõi Đỏ" (asset AI-generated của dự án, prototype v2 30/12/2026) — chọn được trong bản 0.2.0-rion

Người chơi chọn một trong bốn nhân vật trên; CPU điều khiển nhân vật kế tiếp trong danh sách.

## Rion — prototype v2 (30/12/2026)

Rion là nhân vật gốc của dự án (không phải asset chierit): đấu sĩ giáp máy
tầm gần, bộ kỹ năng Quá Tải đã chốt 26/12/2026, hướng hình tượng giáp đen/
mắt đỏ/lõi ngực đỏ/điện đỏ duyệt 30/12/2026. Asset từ RION_RED_CORE_2D pack v2
(AI-generated, chưa kiểm chứng thương mại/phát hành). Số cân bằng là draft.
`skill2_disappear` QA visual FAIL nên không dùng trong game, chờ vẽ lại;
`skill3_ultimate_beam` đủ thân 10/10 frame. Chi tiết canonical:
`docs/game/Characters/Rion/` (identity/skills/animation/balance/
assets-license/integration + checklist QA).

## Ground Monk — đã tích hợp (Issue #12, PR #17)

Lead/Hào đã chốt Ground Monk là nhân vật tiếp theo lúc 18:25 ngày 2026-12-19 (Issue #12). [Asset/Docs] đã tải bản FREE `Elementals_ground_monk_FREE_v1.3.1.zip` từ https://chierit.itch.io/elementals-ground-monk ngày 2026-12-19 (CC BY 4.0, credit "chierit"; không tải/dùng bản FULL/Elemental Mode trả phí), kiểm chứng bằng file thật và đưa 152 frame PNG vào `assets.tar.gz.b64` dưới `assets/ground_monk/<anim>/00.png...` (archive: 383 → 535 PNG; frame giữ nguyên byte so với bản FREE, chỉ đổi tên thư mục/file theo quy ước repo: `j_up`→`jump_up`, `j_down`→`jump_down`, `1_atk`→`attack1`, `2_atk`→`attack2`, `3_atk`→`attack3`, `sp_atk`→`special`, `air_atk`→`air_attack`, `take_hit`→`hurt`; giữ thêm `meditate`).

Số đo file thật (2026-12-19):

- Cả 152 frame cùng canvas **288x128**, khớp Fire Knight/Wind Hashashin. Số frame: idle 6, run 8, jump_up 3, jump_down 3, roll 6, attack1 6, attack2 12, attack3 23, special 25, air_attack 7, defend 13, hurt 6, death 18, meditate 16.
- Bbox alpha idle Ground Monk: x 133–157, y 86–120 (cao 34–35px tuỳ frame, chân ở y=120). So sánh cùng cách đo: Fire Knight idle bbox y 83–126 (cao 44px), Wind Hashashin y 90–126 (cao 37px).
- Lưu ý tích hợp: thân idle Ground Monk thấp hơn Fire Knight (tỉ lệ 44/34,5 ≈ 1,28 nếu muốn cân preview như Wind) và chân cao hơn đáy canvas 6px so với Fire/Wind, nên sprite/preview cần offset riêng để chân chạm đất; [Asset/Docs] không sửa pixel gốc.
- Ground Monk đã tích hợp vào màn hình chọn nhân vật/gameplay qua PR #17 và là nhân vật chọn được cùng Fire Knight/Wind Hashashin, khớp trạng thái ghi trong `README.md`.

## Kiểm chứng license ứng viên

[Asset/Docs] kiểm tra trực tiếp trang nguồn của từng ứng viên ngày **2026-12-19**. Ground Monk đã được Lead chốt, tải bản FREE vào repo và tích hợp qua PR #17; các ứng viên còn lại trong mục này chưa tải asset vào repo và chưa thêm nhân vật khi Lead chưa chốt. Chỗ nào trang nguồn không ghi rõ thì ghi **chưa xác minh**, không suy đoán.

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

## Đề xuất nhân vật tiếp theo: Ground Monk (chierit) — Lead đã chốt (Issue #12)

[Asset/Docs] đề xuất **Ground Monk** là nhân vật tiếp theo nên thêm; Lead/Hào đã chốt ngày 2026-12-19, asset FREE đã được kiểm chứng/đưa vào repo và nhân vật đã tích hợp qua PR #17 (xem mục Ground Monk ở trên). Căn cứ đề xuất ban đầu:

1. **Đủ bộ animation FREE** đúng tiêu chí: idle/run/jump/roll/attack1-3/special/defend/hurt/death, cộng thêm air_atk và meditate.
2. **Cùng series Elementals của chierit** với Fire Knight/Wind Hashashin nên cùng phong cách pixel chi tiết. Trang nguồn Ground Monk không ghi canvas/pixel height; [Asset/Docs] đã đo bằng file thật ngày 2026-12-19: canvas 288x128 khớp Fire Knight/Wind Hashashin, bbox idle cao 34–35px, chân ở y=120 (chi tiết ở mục Ground Monk ở trên).
3. **License rõ ràng nhất trong các ứng viên**: CC BY 4.0 ghi trực tiếp trên trang nguồn, dùng thương mại được, chỉ cần credit "chierit", không bán lại; chỉ dùng bản FREE, không dùng Elemental Mode trả phí.
4. **Ít cơ chế phụ phải thêm nhất** trong nhóm đủ bộ: Metal Bladekeeper kéo theo projectile/trap, Leaf Ranger kéo theo projectile/beam tầm xa; Ground Monk là cận chiến, khớp khung điều khiển hiện tại. Crystal Mauler là lựa chọn dự phòng thứ hai (12 animation FREE đủ bộ, cùng series).

Water Priestess sẽ hoàn thiện bộ bốn nguyên tố gốc (Ground/Wind/Water/Fire) về mặt chủ đề, nhưng thiếu `run`/`roll` đúng tên nên xếp sau Ground Monk theo tiêu chí animation đã chốt.

## Nguyên tắc
Ưu tiên asset miễn phí có sẵn, tôn trọng license/credit, không tự vẽ khi đã có bản phù hợp. Chỉ thêm nhân vật khi animation đủ bộ (idle/run/jump/roll/attack1-3/special/defend/hurt/death) và cùng tỉ lệ pixel chi tiết.
