## Tóm tắt

<!-- PR này thay đổi gì, vì sao? Tiêu đề PR ký tên vai, ví dụ: [Dev-Presentation] ... Ghi Issue liên quan và event_id. -->

- Issue: #
- event_id:
- target_files: <!-- đúng phạm vi đã CLAIM; file ngoài phạm vi phải có Lead mở rộng -->

## Checklist bắt buộc

- [ ] Chỉ sửa các file trong `target_files` đã CLAIM; không sửa trực tiếp `main`
- [ ] CI liên quan success trên đúng head của PR; ghi head/CI/artifact bên dưới
- [ ] QA verdict độc lập trước merge; không tự merge, không tự verdict PR của mình
- [ ] Docs updated: đã cập nhật README/ROSTER/ROADMAP/tài liệu liên quan, hoặc N/A + lý do: ...
- [ ] Asset mới (nếu có): license đã kiểm tra, credit ghi trong `CREDITS.md`, không dùng asset trả phí
- [ ] Secret scan: không có secret/khóa/keystore/credential/build lớn trong diff
- [ ] Chuông/helper evidence khi Issue yêu cầu: bell claim/done commit + thời điểm, `wake_source`
- [ ] Đổi giao diện/trình bày (nếu có): kèm ảnh chụp màn hình chọn nhân vật/trận đấu

## Kiểm chứng

<!-- Đã chạy/kiểm tra gì trên commit nào? Ghi kết quả thật, kể cả phần chưa kiểm chứng được và vì sao. -->

- head:
- CI:
- artifact:
- kiểm thử ở máy:
