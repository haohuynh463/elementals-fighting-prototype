# Roster

## Bản chơi thử đầu (MVP)
- Fire Knight (chierit) — chọn được
- Wind Hashashin (chierit) — chọn được
- Ground Monk (chierit) — chọn được
- Red Metal (prototype nội bộ từ avatar Lead, Issue #141) — chọn được

Người chơi chọn một trong bốn nhân vật trên; CPU điều khiển nhân vật kế tiếp trong danh sách.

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

## Đồng bộ roster + Red Metal (Issue #141, 24/12/2026)

Hào yêu cầu trực tiếp 23:01–23:17+07 ngày 24/12/2026: thêm nhân vật giáp máy **Red Metal** giữ hình tượng avatar hiện tại của Lead (giáp đỏ-vàng, mặt nạ vàng, mắt/mạch/lõi ngực xanh, đèn tay xanh), thân tầm trung linh hoạt; đổi điều khiển toàn roster thành 1 nút ĐÁNH nối combo + Skill 1 + Skill 2 + tuyệt chiêu riêng; đồng bộ animation/skill toàn roster, frame vẽ thêm phải giống 100% nhân vật gốc; số đòn combo: Fire Knight 3, Wind Hashashin 4, Ground Monk 3, Red Metal 3.

### Audit state (frame gốc có sẵn / phái sinh / tween-VFX)

| Nhân vật | idle | move | jump | block-or-roll | normal-combo | Skill 1 | Skill 2 | ultimate | hit-or-KO |
|---|---|---|---|---|---|---|---|---|---|
| Fire Knight | gốc 8 | run gốc 8 | jump_up/down gốc 3+3 | defend 10 + roll 8 gốc | attack1/2/3 gốc = 3 đòn | Flame Slash (frame attack2 gốc) | Flame Burst (frame attack3 gốc) | special gốc 18 | hurt 6 + death 13 gốc |
| Wind Hashashin | gốc 8 | run gốc 8 | jump_up/down gốc 3+3 | defend 8 + roll 6 gốc | attack1/2/3 + attack4 dùng lại frame attack1 gốc, marker/damage riêng = 4 đòn | Wind Dash Slash (frame attack2 gốc) | Cyclone Knives (frame attack3 gốc) | special gốc 30 | hurt 6 + death 19 gốc |
| Ground Monk | gốc 6 | run gốc 8 | jump_up/down gốc 3+3 | defend 13 + roll 6 gốc | attack1/2/3 gốc = 3 đòn | Stone Palm (frame attack2 gốc) | Earth Shock (frame attack3 gốc) | special gốc 25 | hurt 6 + death 18 gốc |
| Red Metal | cutout 6 | run cutout 8 | jump_up/down cutout 3+3 | defend 4 + roll 6 cutout | attack1/2/3 cutout = 3 đòn | Jet Dash cutout 6 + trail VFX | Hand Beam cutout 8 + beam VFX | Chest Beam special cutout 10 + beam VFX | hurt 4 + death 8 cutout |

- Ba nhân vật cũ không vẽ thêm frame trong lát này: Skill 1 dùng frame `attack2` gốc, Skill 2 dùng frame `attack3` gốc, Wind combo đòn 4 dùng frame `attack1` gốc với state/marker/sát thương riêng — giữ identity gate 100% (không redesign/palette/silhouette/trang phục/vũ khí).
- Skill gắn hình tượng: Fire Knight lửa/kiếm lửa, Wind Hashashin gió/tốc độ/dao, Ground Monk đất/đấm đá/chấn động, Red Metal máy móc/phản lực/tia năng lượng/nhiệt. Không còn nhãn Đánh 1/2/3 trong HUD/help/nút cảm ứng.
- Contact sheet đối chiếu gốc vs frame phái sinh + manifest hash: `assets/roster_sync/contact_sheet.png.b64`, `assets/roster_sync/manifest.json` (giải mã contact sheet bằng `tools/unpack_assets.py`).

### Nội tại đặc biệt + tương tác Gemini (Issue #141)

| Nhân vật | Nội tại | Tích lũy | Hiệu lực/tương tác | Tiêu hao/reset |
|---|---|---|---|---|
| Fire Knight | Dấu lửa | Đòn/skill trúng +1 dấu (tối đa 5) lên đối thủ | ≥3 dấu: cháy 2 HP/s trong 3s; combo đòn 3 để vệt than nóng 2,2s, Skill 2 cột nhiệt 2,6s phạt đứng/nhảy trong vùng | Combo đòn 3 trúng kích nổ +2+dấu sát thương rồi reset dấu/cháy |
| Wind Hashashin | Nhịp gió | Đánh trúng hoặc Skill 1 +1 nhịp (tối đa 5) | Mỗi nhịp +6% tốc chạy, Skill 1 hồi nhanh hơn 12%/nhịp; combo đòn 4 chỉ lướt xuyên sau lưng khi đòn trước trúng, trượt dừng trước mặt + recovery dài; Skill 2 lưỡi gió đổi hướng theo W/S giữ | Bị trúng mất 2 nhịp; mỗi 4s không tích mất 1 nhịp |
| Ground Monk | Quán tính đá | Đứng yên +8/s, đỡ +14/s giáp (tối đa 50); di chuyển không mất trắng | Giáp giảm tối đa 40% sát thương, ≥20 kháng ngắt đòn nhẹ; combo đòn cuối/Skill 1 chuyển giáp thành +18% giáp sát thương; sóng đá làm chậm | Combo cuối/Skill 1 tiêu hao nửa giáp; Skill 2 tiêu hao 10 giáp |
| Red Metal | Nhiệt động cơ | Skill 1/2/tuyệt chiêu +25/+35/+50 nhiệt | Đánh thường tiêu hao 10 nhiệt để +3 sát thương; quá nhiệt xả khói/nhiệt cự ly gần | Nhiệt nguội 18/s sau 0,8s; ≥100 quá nhiệt khóa skill/tuyệt chiêu 3s + chậm 35%, nguội về 35 |

HUD hiện combo/cooldown/nội tại hai phía và marker nội tại trên đầu nhân vật. Animation anticipation/active/recovery dùng frame hiện có + VFX nguyên tố (vệt than/cột nhiệt, dư ảnh gió/lưỡi gió xoay, sóng đá, trail phản lực/beam); xem audit frame-source dưới đây.

### Audit frame-source theo hand-drawn gate (Phase 1 Red Metal, 25/12/2026)

- Fire Knight/Wind Hashashin/Ground Monk: `frame_source=original_reused` (frame chierit gốc) — Phase 2, chưa vẽ tay mới, không tuyên bố roster animation hoàn thành.
- Red Metal Phase 1: `frame_source=newly_hand_drawn` — attack1 pilot 12 frame vẽ tay mới (`00.png`–`11.png`, anticipation→active→recovery→transition từng bước nhỏ, duration 0,62s, QA PASS `8055772717`) + attack2 12 frame vẽ tay mới (`00.png`–`11.png`, nối tiếp từ cuối attack1, duration 0,78s, QA PASS `8056547148`) + attack3 12 frame vẽ tay mới (`00.png`–`11.png`, đòn búa hai tay bổ xuống nối tiếp từ cuối attack2, duration 0,95s, QA PASS `8057092619`) + Skill 1 Phản lực xung kích 12 frame vẽ tay mới (`00.png`–`11.png`, guard→nạp phản lực→lao ngang→hãm→hồi guard, duration 0,55s, QA PASS `8057764712`) + Skill 2 Tia năng lượng tay 12 frame vẽ tay mới (`00.png`–`11.png`, guard→nạp vòng năng lượng tay→phóng tia→tan tia→hồi guard, duration 0,9s) + 2 action còn lại mỗi action 4 keyframe vẽ mới (tuyệt chiêu, nội tại nhiệt) = 68 frame trong `assets.tar.gz.b64` (649 PNG); không kéo/duỗi/lật/xoay/tween/warp/morph frame cũ, frame cũ chỉ làm tham chiếu thị giác, attack1/attack2/attack3/skill1 không đổi. Manifest map action/pha/file/SHA: `assets/roster_sync/manifest.json` mục `phase1_red_metal`/`attack1_pilot`/`attack2`/`attack3`/`skill1`/`skill2`; contact sheet hình tượng gốc side-by-side + hàng attack1/attack2/attack3/skill1/skill2: `assets/roster_sync/contact_sheet.png.b64`.
- Identity-rework pilot (25/12/2026, Lead REJECT visual-rework pilot 14:58+07 vì idle cao thon gần chính diện và Attack 01 bulky đọc thành hai nhân vật): idle/guard 6 frame + attack1 12 frame vẽ tay mới từ một identity-lock sheet duy nhất, cùng chiều cao/tỉ lệ đầu-thân-tay-chân (61–63px canvas 288x128, baseline y=124, root x≈140), mặt nạ, mảng vàng ngực/bắp tay/cẳng tay/gối, lõi kim cương xanh, mạch xanh, độ dày giáp; idle là thủ thế chiến đấu cùng góc nhìn/tỉ lệ với attack1, chuỗi idle→anticipation→hit→recovery→guard bước liên tiếp nhỏ (diff 3.67–5.20% canvas), chân trụ bám đất, anchor `sprite_offset`/`preview_offset` y −60 (scale 3.0) chân chạm `GROUND_Y=620`. Tự kiểm side-by-side mẫu gốc/idle/attack/attack2 cùng một nhân vật; vẫn chờ QA visual identity verdict độc lập trước khi Lead gửi Hào, attack2/attack3/Skill1/Skill2/tuyệt chiêu chưa redo, không merge trước Hào duyệt pilot, không tuyên bố Red Metal đạt chất lượng hình ảnh.
- Red Metal state ngoài Phase 1 (run/jump/roll/defend/hurt/death/air_attack): vẫn `transformed_old_frame` placeholder, ghi missing hand-drawn riêng, không tính vào 68 frame Phase 1.
- Preview: `assets/roster_sync/preview/preview_phase1.gif.b64` (68 frame) chỉ là chuỗi frame preview, **không** thay preview game thật. Capture game thật attack1 đã có (preview-capture run `51720333974`, artifact `17822462768`, head `5684779`, QA PASS), attack2 đã có (run `51726999498`, artifact `17825253263`, head `9b1206e`, QA PASS `8056547148`), attack3 đã có (run `51729769710`, artifact `17826389660`, head `a6aa7c8`, QA PASS `8057092619`) và Skill 1 đã có (run `51734007834`, artifact `17827743213`, head `9a4df5e`, QA PASS `8057764712`); capture game thật Skill 2 ở head mới còn **pending** qua preview-capture (`preview-skill2-red-metal`, lặp skill2 từ vị trí cố định); 2 action Phase 1 còn lại và state ngoài Phase 1 chưa có capture game thật.

### Red Metal — nguồn và giới hạn phát hành

- Asset nguồn Lead staging branch `lead/mech-avatar-source-20261224`, commit `b4a3d2a46c85d284b637d5982a9536e9ac271fab`, file `assets/mech_avatar/avatar_source.webp.b64`; ảnh WebP gốc 1600x1600, 682340 byte, SHA-256 `11a64b7058cac3d01baa7a4adf896cd6f77eafc26bb73d86b5b4896cb7b445b5`.
- Xử lý: avatar gốc là hình tượng tham chiếu (mặt nạ vàng, mảng ngực vàng, lõi kim cương xanh, mạch xanh). Phase 1 vẽ mới theo hình tượng đó (attack1 pilot 12 frame, attack2 12 frame, attack3 12 frame, Skill 1 12 frame, Skill 2 12 frame, 2 action còn lại 4 keyframe/action), tách nền trắng, đặt thân cao ~62px trên canvas 288x128 trong `assets.tar.gz.b64` dưới `assets/red_metal/<anim>/00.png`–`11.png` (attack1/attack2/attack3/skill1/skill2) / `00.png`–`03.png` (action còn lại); state ngoài Phase 1 còn là cutout transform placeholder như ghi ở audit trên.
- Đây là **prototype nội bộ theo yêu cầu Hào ngày 24/12/2026, Hào không có ý định phát hành**. Repo hiện public nên asset vẫn lộ trên GitHub. Không tuyên bố asset hết bản quyền; nếu đổi ý phát hành/thương mại phải thay hoặc nguyên bản hoá asset trước phát hành.


## Nguyên tắc
Ưu tiên asset miễn phí có sẵn, tôn trọng license/credit, không tự vẽ khi đã có bản phù hợp. Chỉ thêm nhân vật khi animation đủ bộ (idle/run/jump/roll/attack1-3/special/defend/hurt/death) và cùng tỉ lệ pixel chi tiết.
