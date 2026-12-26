# Progress snapshot validator

Fail-closed validator chạy trước mỗi lần auto-refresh Space tiến độ
(Issue #141): kiểm schema, `main_sha` khớp main được cấp, `updated_at`
không cũ quá 60 phút, `percent` tính lại từ `passed/total`,
`official_percent` chỉ non-null khi có QA verdict PASS exact-head +
`comment_id`, đúng 5 worker không Lead, `open_prs` khớp danh sách được
cấp; snapshot corrupt/thiếu trường exit khác 0 kèm lý do máy đọc được.

```bash
python3 tools/agents/progress_snapshot/progress_snapshot_validator.py \
  snapshot.json --expected-main-sha <40-hex> --expected-open-prs 200,239
python3 tools/agents/progress_snapshot/test_progress_snapshot_validator.py
```

Schema, luật đầy đủ, enforcement/owner/expiry và cách Space refresh gọi
validator: `docs/agents/progress-snapshot-auto-refresh.md`.
