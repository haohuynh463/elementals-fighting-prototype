# Elementals Fighting Prototype

Bản chơi thử game đối kháng 2D bằng Godot 4.3: người chơi chọn **Fire Knight** hoặc **Wind Hashashin**, CPU điều khiển nhân vật còn lại, hướng tới điện thoại và PC.

## Chạy source

Repo lưu 383 file PNG trong `assets.tar.gz.b64` vì kênh push hiện tại chỉ nhận file văn bản. Giải nén asset một lần:

```bash
python3 tools/unpack_assets.py
```

Sau đó mở `project.godot` bằng Godot 4.3+ và chạy scene chính. Godot sẽ tự tạo lại thư mục `.godot/` và các file `.import`.

## Điều khiển

Màn hình chọn nhân vật (hiển thị khi mở game):

- A/D hoặc ←/→: chuyển lựa chọn giữa Fire Knight và Wind Hashashin
- Enter hoặc J: xác nhận và vào trận (CPU là nhân vật còn lại)
- Chuột/cảm ứng: chạm/click vào thẻ nhân vật để chọn và vào trận ngay

Trong trận:

- A/D hoặc ←/→: di chuyển
- W / Space: nhảy
- S / ↓: đỡ (giảm sát thương)
- Shift: lăn (miễn nhiễm trong lúc lăn)
- J / K / L: Attack 1 / 2 / 3
- U: tuyệt chiêu (cần 50 nộ)
- R: đấu lại (giữ nguyên nhân vật đã chọn)
- Esc hoặc C: về màn hình chọn nhân vật
- Điện thoại/web cảm ứng: nút trên màn hình (nút CHỌN NV để về màn hình chọn nhân vật)

## Tính năng MVP

Màn hình chọn nhân vật (preview idle, tên/mô tả ngắn, CPU là nhân vật còn lại), sân rừng phẳng, 2 nhân vật, AI máy đơn giản, di chuyển/nhảy/đỡ/roll, Attack 1/2/3 + air attack + special, thanh máu/nộ, đếm giờ 99, thắng/thua, đấu lại, hiệu ứng trúng đòn/đỡ/tuyệt chiêu.

## Export

Preset Web, Windows, Linux và Android nằm trong `export_presets.cfg`. Build không được commit vào repo. Android hiện còn lỗi cấu hình SDK/keystore trong môi trường build ban đầu; xem Issue liên quan.

## Asset và cộng tác

Ưu tiên asset miễn phí có sẵn trên mạng, tôn trọng license/credit; không tự vẽ khi đã có bản phù hợp. Nguồn và license ở `CREDITS.md`, nhân vật mở rộng ở `ROSTER.md`, quy tắc làm việc của agent ở `AGENTS.md`.
