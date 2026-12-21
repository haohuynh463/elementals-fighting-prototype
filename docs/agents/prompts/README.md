# Prompt registry canonical

- Machine-readable registry: `docs/agents/prompt-registry.json` (Lead + 5 worker, `prompt_version` v3.1.0 Lead-only, khớp contract 1.2.0, `registry_version`/`helper_version` 1.2.0 sau Issue #112 (work-order schema + prompt metadata pilot)).
- Mỗi vai có một file prompt trong thư mục này; registry giữ `prompt_hash` (sha256 nội dung file sau chuẩn hóa CRLF/CR -> LF, không strip BOM/trailing whitespace), `bootstrap` ngắn **có pin** `prompt_version` + `prompt_hash` + `contract_hash` + `helper_version`, và `rollout_pin` cấp registry (hiện `not-rolled-out`, chưa có approved_commit). Helper `tools/agent_helper/agent_helper.py verify` kiểm tra contract hash, đủ 6 vai, prompt hash từng vai, bootstrap pin, helper version/checksum và `--expect-*` pin kỳ vọng — lệch bất kỳ điểm nào đều fail-closed.
- Prompt cố định của từng tài khoản chỉ là bootstrap: trỏ tới registry + lệnh `start` đúng vai kèm `--base-main <full SHA>` + `--work-order-file` + pin đã duyệt. Worker không tự sửa prompt/hook/cron theo file; file đổi không tự áp dụng (contract `supply_chain.auto_apply_new_prompt_on_file_change=false`); file mới merge vào main không tự thành bootstrap đang dùng cho tới đợt rollout chốt approved_commit/pin và xác nhận gom. Helper checksum chỉ chống drift vô ý, không phải xác thực supply-chain — chỉ chạy helper từ commit đã duyệt/QA.
- Đổi prompt/registry: PR + Lead work-order trace + version bump + hash cập nhật + changelog + rollback plan + QA exact-head verdict + Lead merge. Áp dụng vào tài khoản worker là đợt rollout riêng, gom xác nhận trực tiếp một đợt nếu hệ thống chặn (xem `tools/agent_helper/README.md`).
- Không chứa secret hay prompt hệ thống nội bộ trong các file này.

## Changelog
- 1.1.0 (2026-12-21, Issue #107): Gemini gate A1–A7 — bootstrap/rollout pin, prompt pin line + start/commit-event, hash chuẩn hóa LF, helper 1.1.0.
- 1.0.0 (2026-12-21, Issue #107): registry canonical đầu tiên, 6 vai, bootstrap ngắn, hash từng prompt.

## Rollback
Revert bằng PR khôi phục `registry_version`/`helper_version`/`prompt_hash`/bootstrap pin của bản trước; `verify` kèm `--expect-*` pin của bản khôi phục phải PASS trước khi dùng lại. Không sửa trực tiếp `main`; rollback PR vẫn cần QA exact-head + Lead merge.

## Prompt metadata + work-order schema (Issue #112)
- Mỗi prompt có đúng một khối `elementals-prompt-metadata` JSON strict-parse: `role_id/prompt_version/contract_version/ownership_ref/forbidden/startup_steps/escalation`. `ownership_ref` trỏ strict `#/roles/<role_id>/ownership_paths` vào contract (nguồn ownership duy nhất), không lặp paths gây drift; helper `verify` và checker `--check-prompt-metadata` đối chiếu metadata với registry/contract, lệch fail-closed.
- `start` bắt buộc `--work-order-file` schema (compact/full) hoặc `--legacy-work-order-reason` lộ diện trong transition; DONE/verdict kèm `acceptance_results` đủ acceptance id đã bind. Schema ở trạng thái pilot, chưa bắt buộc toàn đội và chưa cài vào worker; file merge không tự áp dụng.

## Changelog bổ sung
- 1.2.0 (2026-12-21, Issue #112): prompt v3.1.0 + metadata block 6 vai, helper/registry/contract 1.2.0, work-order schema pilot; rollout_pin vẫn `not-rolled-out`.
