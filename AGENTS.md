# Quy tắc agent

## Mục tiêu
Phát triển game đối kháng 2D Godot 4 cho điện thoại và PC, phong cách pixel chi tiết, nhân vật lớn như series Elementals của chierit.

## Vai trò
- **Lead:** chia Issue, chốt phạm vi file, duyệt Pull Request và quyết định kiến trúc.
- **Dev:** nhận một Issue, làm trên branch/worktree riêng, mở Pull Request nhỏ và tập trung.
- **QA:** chạy kiểm thử headless, kiểm tra regression, cân bằng và báo lỗi có bước tái hiện.

## Quy trình
1. Mỗi Issue chỉ có một agent giữ tại một thời điểm; ghi rõ file được phép sửa.
2. Không sửa trực tiếp `main`; dùng branch riêng và Pull Request.
3. Không tự merge Pull Request của chính mình nếu chưa có kiểm tra độc lập.
4. Khi hết quota hoặc bị chặn, để lại handoff gồm Issue, branch, commit gần nhất, việc đã xong, test đang hỏng và bước tiếp theo.
5. Chạy kiểm thử liên quan trước khi xin duyệt; ghi kết quả trong Pull Request.

## Asset
- Ưu tiên asset miễn phí có sẵn trên mạng; không tự vẽ asset khi đã có bản phù hợp.
- Kiểm tra license trước khi dùng và ghi credit đầy đủ trong `CREDITS.md`.
- Không đưa asset trả phí, build lớn, secret, keystore hoặc credential vào repo.
- Chỉ thêm nhân vật khi đủ animation, cùng tỉ lệ và phong cách pixel chi tiết.

## Kiểm chứng
- Mở dự án bằng Godot 4.3 hoặc bản tương thích.
- Chạy game/headless đủ lâu để phát hiện lỗi script.
- Kiểm tra điều khiển PC và cảm ứng khi thay đổi gameplay/UI.
