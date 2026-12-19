# Elementals Fighting Prototype

Bản chơi thử game đối kháng 2D bằng Godot 4.3: **Fire Knight** (người chơi) đấu **Wind Hashashin** (máy), hướng tới điện thoại và PC.

## Chạy source

Repo lưu 383 file PNG trong `assets.tar.gz.b64` vì kênh push hiện tại chỉ nhận file văn bản. Giải nén asset một lần:

```bash
python3 tools/unpack_assets.py
```

Sau đó mở `project.godot` bằng Godot 4.3+ và chạy scene chính. Godot sẽ tự tạo lại thư mục `.godot/` và các file `.import`.

## Điều khiển

- A/D hoặc ←/→: di chuyển
- W / Space: nhảy
- S / ↓: đỡ (giảm sát thương)
- Shift: lăn (miễn nhiễm trong lúc lăn)
- J / K / L: Attack 1 / 2 / 3
- U: tuyệt chiêu (cần 50 nộ)
- R: đấu lại
- Điện thoại/web cảm ứng: nút trên màn hình

## Tính năng MVP

Sân rừng phẳng, 2 nhân vật, AI máy đơn giản, di chuyển/nhảy/đỡ/roll, Attack 1/2/3 + air attack + special, thanh máu/nộ, đếm giờ 99, thắng/thua, đấu lại, hiệu ứng trúng đòn/đỡ/tuyệt chiêu.

## Export

Preset Web, Windows, Linux và Android nằm trong `export_presets.cfg`. Build không được commit vào repo. Android hiện còn lỗi cấu hình SDK/keystore trong môi trường build ban đầu; xem Issue liên quan.

## Asset và cộng tác

Ưu tiên asset miễn phí có sẵn trên mạng, tôn trọng license/credit; không tự vẽ khi đã có bản phù hợp. Nguồn và license ở `CREDITS.md`, nhân vật mở rộng ở `ROSTER.md`, quy tắc làm việc của agent ở `AGENTS.md`.
