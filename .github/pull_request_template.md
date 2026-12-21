## Tóm tắt

<!-- PR này thay đổi gì, vì sao? Tiêu đề PR ký tên vai, ví dụ: [Dev-Presentation] ... Ghi Issue liên quan và event_id. -->

- Issue: #
- event_id:
- target_files: <!-- đúng phạm vi đã CLAIM; file ngoài phạm vi phải có Lead mở rộng -->
- work_order_profile: <!-- pilot schema Issue #109: full|compact|none; none nếu work order chưa có khối elementals-work-order -->
- acceptance_ids: <!-- các acceptance id trong work order mà PR/DONE đối chiếu từng mục, ví dụ A1-A11; none nếu không có -->

## Docs-sync (bắt buộc, máy đọc được)

<!-- Giữ đúng MỘT dòng docs_sync với một giá trị: updated nếu đã sửa tài liệu tương ứng theo mapping docs_sync trong docs/agents/contract.json (giải thích ở tools/docs_sync/README.md); not_required chỉ khi thật sự không cần tài liệu và phải ghi docs_sync_reason cụ thể. Thiếu field/reason hoặc thiếu tài liệu tương ứng thì CI docs-sync FAIL. Xóa dòng hướng dẫn này và thay placeholder bên dưới. -->

docs_sync: <updated|not_required>
docs_sync_reason: <chỉ bắt buộc khi not_required: lý do cụ thể, không rỗng/placeholder/quá ngắn>

## Contract / QA exact-head / exception / Gemini Reviewer

<!-- Nguồn máy đọc được duy nhất: docs/agents/contract.json. Điền các trường dưới đây khi PR đụng prompt/contract/process; không đụng thì ghi contract_touch: no và để các trường contract trống/ghi n/a theo hướng dẫn từng dòng. QA verdict chỉ hợp lệ cho đúng head SHA đầy đủ 40 ký tự; head đổi thì verdict cũ hết hiệu lực. -->

contract_touch: <yes|no>
contract_version: <bắt buộc khi contract_touch: yes; version trong docs/agents/contract.json của PR này>
contract_hash: <bắt buộc khi contract_touch: yes; sha256:... khớp contract_version>
qa_exact_head_sha: <head SHA đầy đủ 40 ký tự mà QA phải verdict; cập nhật khi head đổi>
exception_expires_at: <chỉ khi xin ngoại lệ: ISO kèm múi giờ, kèm owner/lý do/người duyệt trong PR body; không xin ngoại lệ thì ghi none>
gemini_reviewer_triggered: <yes|no; trigger theo gemini_reviewer trong contract>
gemini_record: <bắt buộc khi triggered: gate/issue/pr/head_sha, trigger_reason, context_sources, accounts_tried, model_used, fallback_used, confidence_gemini/confidence_lead, findings, Lead accepted/rejected kèm bằng chứng, owner_response, qa_verdict_ref, pilot_metrics; không trigger thì ghi none>

## Checklist bắt buộc

- [ ] Chỉ sửa các file trong `target_files` đã CLAIM; không sửa trực tiếp `main`
- [ ] CI liên quan (gồm workflow docs-sync) success trên đúng head của PR; ghi head/CI/artifact bên dưới
- [ ] QA verdict độc lập trước merge; không tự merge, không tự verdict PR của mình
- [ ] Docs-sync: đúng một dòng `docs_sync:` ở trên; `not_required` kèm `docs_sync_reason:` cụ thể; tài liệu tương ứng theo mapping gameplay/asset/CI/process/plan đã sửa cùng PR nếu `updated`
- [ ] Asset mới (nếu có): license đã kiểm tra, credit ghi trong `CREDITS.md`, không dùng asset trả phí
- [ ] Secret scan: không có secret/khóa/keystore/credential/build lớn trong diff
- [ ] Đụng prompt/contract/process (nếu có): PR + Lead work-order trace + QA exact-head + version bump + hash cập nhật + changelog + rollback; file đổi không tự áp dụng luật mới
- [ ] QA verdict đúng `qa_exact_head_sha` (40 ký tự) và CI success cùng head; head đổi đã xin verdict lại
- [ ] Ngoại lệ (nếu có): owner/lý do/`exception_expires_at`/người duyệt đã ghi, chưa quá hạn; không ngoại lệ cho secret/direct-main/head mismatch
- [ ] Gemini Reviewer (nếu trigger): record đủ gate/issue/pr/head, account/model/fallback/confidence, Lead/owner accepted-rejected, pilot metrics; mặc định 1 vòng/cổng
- [ ] Chuông/helper evidence khi Issue yêu cầu: bell claim/done commit + thời điểm, `wake_source`
- [ ] Work order có acceptance list (pilot schema): DONE đối chiếu từng acceptance `id` với bằng chứng; changed files chỉ trong `target_files` đã CLAIM
- [ ] Đổi giao diện/trình bày (nếu có): kèm ảnh chụp màn hình chọn nhân vật/trận đấu

## Kiểm chứng

<!-- Đã chạy/kiểm tra gì trên commit nào? Ghi kết quả thật, kể cả phần chưa kiểm chứng được và vì sao. -->

- head:
- CI:
- artifact:
- kiểm thử ở máy:
