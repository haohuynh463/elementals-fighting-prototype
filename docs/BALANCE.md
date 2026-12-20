# Cân bằng nhân vật và AI máy — baseline (Issue #3)

Tài liệu này ghi lại baseline thông số đòn đánh hiện tại, lấy trực tiếp từ
hằng số `CHARACTER_STATS` trong `scripts/main.gd` bằng tool
`tools/balance_report.py`. Mỗi nhân vật có bảng `attacks` và `anim_durations`
riêng; giá trị baseline của Fire Knight, Wind Hashashin và Ground Monk
(Issue #12) hiện vẫn giống hệt nhau vì chưa tinh chỉnh cân bằng riêng. Đây là số liệu tĩnh để đối
chiếu khi chỉnh cân bằng sau này, chưa phải kết luận cân bằng cuối cùng.

## Hướng AI đối thủ

Giữ **AI kịch bản** (scripted AI) và ưu tiên game feel/cân bằng; **chưa làm
RL** (reinforcement learning) cho AI đối thủ. ML/RL trải nghiệm là ý tưởng
chưa chốt, không tự triển khai khi chưa có quyết định mới của Hào/Lead (xem
`docs/ROADMAP.md`). Mục này chỉ ghi hướng, không đổi số liệu cân bằng.

## Cách chạy

Từ gốc repo:

```sh
python3 tools/balance_report.py
```

Tool chỉ dùng thư viện chuẩn của Python, parse `CHARACTER_STATS` bằng regex
và đếm ngoặc (không `eval`/`exec` file GDScript) rồi in một bảng Markdown cho
từng nhân vật ra stdout.
Muốn chỉ định file nguồn khác:

```sh
python3 tools/balance_report.py --source scripts/main.gd
```

Sau khi sửa thông số trong `scripts/main.gd`, chạy lại tool và cập nhật phần
bảng dưới đây bằng output mới; không sửa tay các con số trong bảng.

## Baseline hiện tại

Output thật của `python3 tools/balance_report.py` tại thời điểm lập tài liệu:

<!-- balance_report:begin -->
### Fire Knight (`fire_knight`)

| Đòn | Sát thương | Tầm (px) | Năng lượng (`energy`) | Thời điểm chạm | Thời lượng (s) | DPS lý thuyết |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `attack1` | 7 | 150 | 12 | 0.248s (0.45 × thời lượng) | 0.55 | 12.73 |
| `attack2` | 11 | 175 | 16 | 0.400s (0.5 × thời lượng) | 0.8 | 13.75 |
| `attack3` | 16 | 205 | 20 | 0.578s (0.55 × thời lượng) | 1.05 | 15.24 |
| `air_attack` | 9 | 165 | 12 | 0.248s (0.45 × thời lượng) | 0.55 | 16.36 |
| `special` | 24 | 280 | 0 | 0.690s (0.6 × thời lượng) | 1.15 | 20.87 |

### Wind Hashashin (`wind_hashashin`)

| Đòn | Sát thương | Tầm (px) | Năng lượng (`energy`) | Thời điểm chạm | Thời lượng (s) | DPS lý thuyết |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `attack1` | 7 | 150 | 12 | 0.248s (0.45 × thời lượng) | 0.55 | 12.73 |
| `attack2` | 11 | 175 | 16 | 0.400s (0.5 × thời lượng) | 0.8 | 13.75 |
| `attack3` | 16 | 205 | 20 | 0.578s (0.55 × thời lượng) | 1.05 | 15.24 |
| `air_attack` | 9 | 165 | 12 | 0.248s (0.45 × thời lượng) | 0.55 | 16.36 |
| `special` | 24 | 280 | 0 | 0.690s (0.6 × thời lượng) | 1.15 | 20.87 |

### Ground Monk (`ground_monk`)

| Đòn | Sát thương | Tầm (px) | Năng lượng (`energy`) | Thời điểm chạm | Thời lượng (s) | DPS lý thuyết |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `attack1` | 7 | 150 | 12 | 0.248s (0.45 × thời lượng) | 0.55 | 12.73 |
| `attack2` | 11 | 175 | 16 | 0.400s (0.5 × thời lượng) | 0.8 | 13.75 |
| `attack3` | 16 | 205 | 20 | 0.578s (0.55 × thời lượng) | 1.05 | 15.24 |
| `air_attack` | 9 | 165 | 12 | 0.248s (0.45 × thời lượng) | 0.55 | 16.36 |
| `special` | 24 | 280 | 0 | 0.690s (0.6 × thời lượng) | 1.15 | 20.87 |

- DPS lý thuyết = sát thương / thời lượng animation, giả định đòn nào cũng trúng và lặp lại ngay khi hết animation; chưa tính trượt, đỡ đòn, hồi chiêu hay khoảng nghỉ giữa các đòn.
- Cột năng lượng là giá trị thô của trường `energy` trong bảng `attacks` của từng nhân vật; báo cáo này chưa tính chi phí kích hoạt, tốc độ hồi năng lượng hay năng lượng nhận khi bị đánh.
- Nhận xét: Các nhân vật đã có bảng `attacks` và `anim_durations` riêng trong `CHARACTER_STATS`, nhưng giá trị baseline hiện tại của các nhân vật vẫn giống hệt nhau. Khác biệt cân bằng giữa các nhân vật chưa nằm ở các thông số này.
<!-- balance_report:end -->

Đọc nhanh baseline:

- Đòn càng nặng càng chạm muộn và thời lượng càng dài (`attack1` chạm ở
  0.248s, `special` ở 0.690s), đổi lại sát thương, tầm và DPS lý thuyết cao hơn.
- `air_attack` có DPS lý thuyết cao thứ hai (16.36) dù sát thương chỉ 9, vì
  thời lượng ngắn (0.55s) — cần để mắt khi playtest xem đòn trên không có bị
  lạm dụng hay không.
- `special` có DPS lý thuyết cao nhất (20.87) và tầm xa nhất (280px), nhưng
  chạm muộn nhất; cột `energy` của nó bằng 0 trong bảng `attacks`, nên bảng này
  một mình không nói được tần suất dùng `special` thực tế.

## Giới hạn của baseline này

- **Chưa đo AI máy:** chưa có số liệu về tần suất AI ra quyết định, cách AI
  chọn đòn, tỉ lệ đòn trúng/trượt, hay sát thương AI gây/nhận theo thời gian.
  Baseline này không kết luận AI mạnh hay yếu.
- **Chưa playtest:** chưa có dữ liệu người chơi thật (tỉ lệ thắng, thời gian
  hạ gục, đòn được dùng nhiều nhất, cảm giác điều khiển trên PC và cảm ứng).
  DPS lý thuyết giả định trúng 100% nên luôn lạc quan hơn thực tế.
- **Chưa tính các cơ chế ngoài bảng thông số:** đỡ đòn, trạng thái bị đánh,
  lăn/nhảy né, chi phí kích hoạt và hồi năng lượng, máu tối đa và thời gian
  trận. Muốn kết luận về vòng lặp năng lượng hay thời gian hạ gục phải đo
  thêm các phần này.
- **Các nhân vật chưa khác nhau về thông số:** Fire Knight, Wind Hashashin và
  Ground Monk đã có bảng `attacks`/`anim_durations` riêng trong
  `CHARACTER_STATS`, nhưng giá trị baseline hiện tại vẫn giống hệt nhau, nên
  chưa có cơ sở số liệu để nói nhân vật nào mạnh hơn.

## Bước tiếp theo

1. QA chạy lại `python3 tools/balance_report.py` và đối chiếu output với bảng
   baseline ở trên trên đúng commit được duyệt.
2. Playtest có ghi chép: tỉ lệ thắng/thua, thời gian mỗi trận, tần suất dùng
   từng đòn (đặc biệt `air_attack` và `special`), trên cả PC và cảm ứng.
3. Đo AI máy bằng số liệu: số đòn AI tung ra theo phút, tỉ lệ trúng, sát
   thương gây/nhận, thời gian phản ứng — trước khi chỉnh độ khó hay thông số.
4. Nếu muốn các nhân vật khác nhau về lối chơi, chỉnh bảng riêng của từng
   nhân vật trong `CHARACTER_STATS`; mỗi lần chỉ chỉnh một ít thông số, chạy
   lại tool cập nhật baseline và playtest lại, tránh chỉnh nhiều thứ cùng lúc
   rồi không biết thay đổi nào gây ra kết quả.
