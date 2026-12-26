# Progress snapshot validator

Fail-closed validator chạy trước mỗi lần auto-refresh Space tiến độ
(Issue #141): kiểm schema strict (trường lạ/sai kiểu/`bool`-as-number/
số không hữu hạn `NaN`/`Infinity` đều reject), `main_sha` khớp main
được cấp, `updated_at` không cũ quá `--max-age-minutes` (caller phải
cấp số hữu hạn dương <= 43200 phút/30 ngày, mặc định 60; `1e308`
bị reject `max_age_minutes_invalid`, không tắt được stale), `percent` bằng đúng giá trị tính
lại từ `passed/total` làm tròn 2 số (epsilon `1e-9`),
`official_percent` chỉ non-null khi có QA verdict PASS exact-head +
`comment_id`, đúng 5 worker không Lead, `open_prs` khớp danh sách được
cấp; snapshot corrupt (JSON/UTF-8/khóa trùng/lồng sâu >= 10000 cấp
`snapshot_corrupt`/lone surrogate `lone_surrogate_string`)/thiếu
trường exit khác
0 kèm lý do máy đọc được.

```bash
python3 tools/agents/progress_snapshot/progress_snapshot_validator.py \
  snapshot.json --expected-main-sha <40-hex> --expected-open-prs 200,239
python3 tools/agents/progress_snapshot/test_progress_snapshot_validator.py
```

Schema, luật đầy đủ, enforcement/owner/expiry và cách Space refresh gọi
validator: `docs/agents/progress-snapshot-auto-refresh.md`.
