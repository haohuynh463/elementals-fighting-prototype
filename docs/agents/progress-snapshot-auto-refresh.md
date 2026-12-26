# Progress snapshot auto-refresh validator (Issue #141)

Space tiến độ từng stale/không tải được và snapshot `main_sha` stale đã
làm QA FAIL. Validator này là cổng máy ép chạy **trước** mỗi lần
auto-refresh Space: snapshot không qua validator thì không được publish
như dữ liệu mới.

- **Owner:** Dev-Presentation (validator + tài liệu này); Lead cấp
  `main` SHA và danh sách open PR hiện hành khi refresh; QA verdict
  độc lập exact-head trước khi Lead merge.
- **Enforcement:** `tools/agents/progress_snapshot/progress_snapshot_validator.py`
  fail-closed, exit code khác 0 kèm lý do máy đọc được (JSON trên
  stdout). Refresh chỉ publish khi exit 0; exit khác 0 thì giữ bản cũ
  kèm nhãn stale/lỗi, không ghi đè bằng snapshot hỏng và không tự
  nâng `official_percent` khỏi `null`.
- **Expiry/review:** rà lại khi schema snapshot/Space đổi, khi thành
  phần vai trò đổi, hoặc chậm nhất 2027-01-26; đổi luật phải qua PR
  riêng + QA verdict exact-head + Lead merge, không sửa lặng lẽ.
- **Phạm vi slice này:** chỉ thêm validator + test + tài liệu. Không tự
  sửa Space, không sửa `docs/agents/infra-progress*`, và
  `official_percent` giữ `null` cho tới khi có QA PASS exact-head.

## Schema snapshot v1

```json
{
  "schema_version": 1,
  "main_sha": "<40-hex SHA của main mà snapshot chụp>",
  "updated_at": "2026-12-26T08:45:00+07:00",
  "passed": 14,
  "total": 100,
  "percent": 14.0,
  "official_percent": null,
  "qa_verdict": null,
  "workers": ["Dev-Gameplay", "Dev-Presentation", "Dev-Platform",
              "QA", "Character/Content"],
  "open_prs": [200, 239]
}
```

`workers` nhận chuỗi vai trò hoặc object chỉ gồm `role` (kèm `state`
chuỗi nếu có). Schema strict: trường lạ ở cấp snapshot/`qa_verdict`/
worker object, trường bắt buộc thiếu/sai kiểu (kể cả `bool` thay cho
số, `schema_version` phải là int đúng `1`, không nhận `1.0`), số
không hữu hạn (`NaN`/`Infinity`/`-Infinity`, kể cả token trong JSON)
và khóa JSON trùng đều fail-closed.

## Luật kiểm tra

1. `main_sha` phải là SHA đầy đủ 40 ký tự hex và khớp
   `--expected-main-sha` do caller cấp; lệch => `stale_main_sha`,
   `stale: true`.
2. `updated_at` phải parse được kèm múi giờ; tuổi lớn hơn
   `--max-age-minutes` (mặc định 60) => `stale_updated_at`,
   `stale: true`. Timestamp ở tương lai quá 5 phút cũng fail.
   Tham số caller `--max-age-minutes` phải là số hữu hạn dương và
   không vượt chặn trên 43200 phút (30 ngày);
   `nan`/`inf`/`<= 0`/`> 43200` (kể cả `1e308`)/không parse được =>
   exit 2 `max_age_minutes_invalid` (không tắt được kiểm tra stale,
   không tràn `max_age * 60`).
3. `percent` phải bằng đúng `100 * passed / total` tính lại làm tròn
   2 số thập phân (chỉ dung sai epsilon `1e-9` cho biểu diễn float;
   lệch `0.009` hay `0.01` đều fail); sai => `percent_mismatch`.
   `percent`/`official_percent` không hữu hạn => `*_invalid`.
4. `official_percent` chỉ non-null khi `qa_verdict` là
   `{"verdict": "PASS", "exact_head": "<= main_sha>", "comment_id": <số nguyên dương>}`
   và bằng percent tính lại. Thiếu/sai bất kỳ phần nào =>
   fail-closed, giữ `null`.
5. `workers` đúng 5 vai worker ở trên, không trùng, không có `Lead`.
6. `open_prs` khớp đúng `--expected-open-prs` do caller cấp (không
   trùng, số nguyên dương; chuỗi rỗng nghĩa là không có PR mở).
7. JSON corrupt (kể cả UTF-8 hỏng `snapshot_corrupt_utf8`, token
   `NaN`/`Infinity` `non_finite_constant:...`, khóa trùng
   `duplicate_key:...`, lồng sâu >= 10000 cấp
   `snapshot_corrupt` exit 2 không traceback, và lone surrogate
   `\\ud800` ở bất kỳ tên trường/chuỗi nào cấp
   snapshot/`qa_verdict`/worker `lone_surrogate_string` không
   false-pass), file thiếu/không đọc được, trường
   thiếu/lạ => exit khác 0 với mã lỗi máy đọc được
   (`snapshot_corrupt_json:...`, `missing_field:...`,
   `unknown_field:...`). Caller không cấp expected main/open PRs,
   hoặc cấp sai kiểu/trùng/`bool` trong danh sách open PR, cũng
   fail-closed (`missing_expected_*`/`expected_*_invalid` ở tầng
   hàm; CLI bắt buộc hai cờ này).

## Cách Space refresh gọi validator

```bash
python3 tools/agents/progress_snapshot/progress_snapshot_validator.py \
  snapshot.json \
  --expected-main-sha <SHA main hiện hành, 40 hex> \
  --expected-open-prs 200,239,240
# exit 0: {"ok": true, "stale": false, "errors": []} -> được publish
# exit 1: validation fail/stale -> không publish bản mới
# exit 2: snapshot corrupt/không đọc được hoặc cờ caller sai
```

`--now <ISO kèm múi giờ>` chỉ dùng cho test/replay. Test
fault-injection (stale main, cũ >60 phút, percent sai/biên dung sai
`14.009`/`0.01`, `NaN`/`Infinity` percent/official, caller
`--max-age-minutes` nan/inf/âm/`1e308` vượt chặn trên, deep-nesting
10000 cấp, lone surrogate, `schema_version=1.0`, trường lạ,
official không verdict, thừa Lead/thiếu worker, corrupt
JSON/UTF-8/khóa trùng, ...) ở
`tools/agents/progress_snapshot/test_progress_snapshot_validator.py`:

```bash
python3 -m unittest tools.agents.progress_snapshot.test_progress_snapshot_validator
python3 tools/agents/progress_snapshot/test_progress_snapshot_validator.py
```
