# Prompt registry canonical

- Machine-readable registry: `docs/agents/prompt-registry.json` (Lead + 5 worker, `prompt_version` v3.0.0 Lead-only, khớp contract 1.1.0).
- Mỗi vai có một file prompt trong thư mục này; registry giữ `prompt_hash` (sha256 nội dung file), `bootstrap` ngắn và `helper_version` pin. Helper `tools/agent_helper/agent_helper.py verify` kiểm tra contract hash, đủ 6 vai, prompt hash từng vai và helper version/checksum — lệch bất kỳ điểm nào đều fail-closed.
- Prompt cố định của từng tài khoản chỉ là bootstrap: trỏ tới registry + lệnh `start` đúng vai. Worker không tự sửa prompt/hook/cron theo file; file đổi không tự áp dụng (contract `supply_chain.auto_apply_new_prompt_on_file_change=false`).
- Đổi prompt/registry: PR + Lead work-order trace + version bump + hash cập nhật + changelog + rollback plan + QA exact-head verdict + Lead merge. Áp dụng vào tài khoản worker là đợt rollout riêng, gom xác nhận trực tiếp một đợt nếu hệ thống chặn (xem `tools/agent_helper/README.md`).
- Không chứa secret hay prompt hệ thống nội bộ trong các file này.

## Changelog
- 1.0.0 (2026-12-21, Issue #107): registry canonical đầu tiên, 6 vai, bootstrap ngắn, hash từng prompt.

## Rollback
Revert bằng PR khôi phục `registry_version`/`helper_version`/`prompt_hash` của bản trước; `verify` phải PASS trên bản khôi phục trước khi dùng lại. Không sửa trực tiếp `main`; rollback PR vẫn cần QA exact-head + Lead merge.
