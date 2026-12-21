## Tóm tắt

<!-- PR này thay đổi gì, vì sao? Tiêu đề PR ký tên vai, ví dụ: [Dev-Presentation] ... Ghi Issue liên quan và event_id. -->

- Issue: #
- event_id:
- target_files: <!-- đúng phạm vi đã CLAIM; file ngoài phạm vi phải có Lead mở rộng -->

## Docs-sync (bắt buộc, máy đọc được)

<!-- Giữ đúng MỘT dòng docs_sync với một giá trị: updated nếu đã sửa tài liệu tương ứng theo mapping trong tools/docs_sync/README.md; not_required chỉ khi thật sự không cần tài liệu và phải ghi docs_sync_reason cụ thể. Thiếu field/reason hoặc thiếu tài liệu tương ứng thì CI docs-sync FAIL. Xóa dòng hướng dẫn này và thay placeholder bên dưới. -->

docs_sync: <updated|not_required>
docs_sync_reason: <chỉ bắt buộc khi not_required: lý do cụ thể, không rỗng/placeholder/quá ngắn>

## Checklist bắt buộc

- [ ] Chỉ sửa các file trong `target_files` đã CLAIM; không sửa trực tiếp `main`
- [ ] CI liên quan (gồm workflow docs-sync) success trên đúng head của PR; ghi head/CI/artifact bên dưới
- [ ] QA verdict độc lập trước merge; không tự merge, không tự verdict PR của mình
- [ ] Docs-sync: đúng một dòng `docs_sync:` ở trên; `not_required` kèm `docs_sync_reason:` cụ thể; tài liệu tương ứng theo mapping gameplay/asset/CI/process/plan đã sửa cùng PR nếu `updated`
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
