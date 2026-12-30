# Rion — Balance DRAFT (prototype v2, chưa chốt số)

**Mọi số trong file này là draft/prototype để chơi thử, KHÔNG phải cân
bằng đã chốt.** Chỉ cơ chế trong [skills.md](skills.md) và các mốc sau là
đã chốt: tê liệt laser 0,25s, Quá Nhiệt tối thiểu 5s, giảm hồi chiêu
Chiêu 2 0,25s/đòn đánh thường trúng, ngưỡng Quá Tải 100%.

## Số draft dùng trong prototype v2

| Nhóm | Thông số draft |
|---|---|
| Stats | HP 1150 · ATK 100 · DEF phẳng 12 · đi 260 px/s · chạy 340 px/s · nhảy −620 px/s · trọng lực 1600 px/s² |
| Cap chung (draft) | tốc độ di chuyển ≤520 px/s · tốc độ đánh ≤×2,0 |
| Nội tại / 1% Quá Tải | sát thương gây +0,4% · nhận +0,3% · giáp ảo nhận +0,5% |
| Quá Tải | hover +6%/s · Chiêu 3 +8%/s · giảm sau 2s ngừng nhận, −8%/s · Quá Nhiệt −20%/s |
| Combo thường | scale ATK 0,85 / 0,90 / 1,25 / 1,10 (laser) · knockback 120/140/420/60 px/s |
| Chiêu 1 (K) | tốc độ +0,5%/1% Quá Tải · tầm áp sát 140 + 1,2px/1% · lướt 0,12s, dừng cách mục tiêu 56px |
| Chiêu 2 (L) | hồi chiêu 12s · burst 0,80 ATK, bán kính 110px, knockback 360 · giáp ảo 1,80 ATK · cap 3,00 ATK (thường) / 4,50 ATK (Chiêu 3) · tốc đánh +0,35%/1% khi khiên còn · thời lượng khiên cố định 8s draft/tunable (tự tan kể cả HP đầy/Quá Tải 0%, cast lại làm mới) · chuyển hóa tối đa 6% giáp ảo/s ở 100% Quá Tải, tỉ lệ tuyến tính |
| Chiêu 3 (U) | Cross 1,15 ATK, knockback 200 + 2,0/1% Quá Tải · rút HP cơ bản 12 HP/s từ 100% · chùm lõi ngực ATK×(3,5 + 2,0×QuáTải/100) |
| Frame data | startup/active/recovery/hitstop đều draft, chưa playtest chốt |

## Giả định prototype cần xác nhận khi tune

1. DEF phẳng trừ trước hệ số nhận sát thương của Quá Tải (công thức phòng
   thủ chưa chốt).
2. Chuyển hóa giáp ảo trong Chiêu 3 cộng lại không nhân bonus giáp ảo
   (chống vòng lặp tự sinh giáp).
3. Sau chùm lõi ngực/tắt Chiêu 3, % Quá Tải giữ nguyên rồi Quá Nhiệt/giảm
   dần xử lý (không reset về 0).
4. Cast/transform vẫn nhận sát thương, không bất tử/super-armor.
5. Grace nối combo 0,30s sau khi animation kết thúc (draft).

## Cách tune / ghi nhận

Chỉnh một nhóm mỗi lần; ghi TTK mục tiêu chuẩn, % thời gian ở từng tier
Quá Tải, số lần Quá Nhiệt/ván, HP tự rút mỗi lần Chiêu 3, giáp ảo trung
bình. Laser đòn 4 là bảo hiểm tầm xa, không được thành nguồn sát thương
chính. Khi số được chốt: cập nhật đồng bộ file này + code/data và bỏ nhãn
draft theo từng thông số đã chốt.
