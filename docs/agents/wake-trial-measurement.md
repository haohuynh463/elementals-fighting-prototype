# Wake-trial measurement validator (Issue #141)

Validator đo trial wake fail-closed cho so sánh nhóm A (Muse Connection
pointer) với nhóm B (cách cũ: GitHub signal/hook/cron). Mục đích: một
trial A/B bẩn confounder — CLAIM trước pointer, worker không idle lúc
assign, thiếu timestamp, lệch size_class, cron chen vào mẫu nhóm A —
không được biến thành kết luận thắng/thua. Mẫu bẩn bị gắn cờ
`confounded` kèm lý do tường minh và bị loại khỏi mọi median/max; mẫu
sai schema bị `invalid` và CLI thoát khác 0.

- Code: `tools/agents/wake_trial/validate_wake_trial.py`
- Test: `tools/agents/wake_trial/test_validate_wake_trial.py`
- Owner: Dev-Gameplay (đo lường); Lead quyết định dùng kết quả để đổi
  protocol hay không. Validator không tự đổi protocol/acceptance.

## Schema mẫu

Đầu vào JSON: một list mẫu, hoặc object `{"samples": [...]}`.

| Trường | Kiểu | Ghi chú |
|---|---|---|
| `event_id` | string | chuẩn hóa khoảng trắng (strip/gộp) trước dedupe; trùng sau chuẩn hóa → cả hai `duplicate_event` |
| `role` | string | vai worker, vd `gameplay`, `qa` |
| `group` | `"A"` \| `"B"` | A = pointer, B = signal/hook/cron cũ |
| `size_class` / `expected_size_class` | string | lệch nhau → `size_mismatch` |
| `idle_at_assign` | bool | `false` → `not_idle_at_assign` |
| `assign_ts` | ISO-8601 có timezone, không `null` | mốc Lead ASSIGN; `null` → `invalid_timestamp:assign_ts` |
| `pointer_ts` | ISO-8601 hoặc `null` | bắt buộc với A; B có pointer → `unexpected_pointer_ts` |
| `claim_ts` | ISO-8601 có timezone, không `null` | CLAIM trước pointer → `claim_before_pointer`; `null` → invalid |
| `first_progress_ts` | ISO-8601 hoặc `null` | thiếu → mẫu chưa hoàn chỉnh, confounded |
| `checkpoint_ts` | ISO-8601 có timezone, không `null` | mốc checkpoint Lead giao; `null` → invalid |
| `done_ts` | ISO-8601 hoặc `null` | thiếu → confounded |
| `duplicate_attempts` | int ≥ 0 | > 0 → gắn cờ, confounded |
| `card_count` | int ≥ 0 | > 0 → gắn cờ, confounded |
| `wake_source` | string | whitelist theo nhóm (xem dưới); nguồn lạ/không khớp nhóm → confounded |

Timestamp thiếu timezone hoặc không parse được là lỗi schema
(`invalid_timestamp:<field>`), không phải confounder: nguồn mẫu phải
sửa trước khi đo. Chỉ `pointer_ts`/`first_progress_ts`/`done_ts` được
phép `null` (mẫu chưa hoàn chỉnh → confounded); `assign_ts`/`claim_ts`/
`checkpoint_ts` bằng `null` là invalid, không bao giờ tính clean.
Schema là strict: trường ngoài danh sách trên (vd `confounders`,
`hook_wake`) bị reject máy đọc được `unknown_field:<field>` → invalid,
không được giấu confounder trong trường lạ. Khóa JSON trùng ở bất kỳ
cấp lồng nhau nào (vd `"duplicate_attempts": 5` rồi `0`) bị reject
`duplicate_key:<field>` → malformed exit 3, không last-key-wins giấu
confounder; đầu vào lồng quá sâu cũng là malformed exit 3 kèm JSON
report, không traceback. Trường string của schema (`event_id`,
`role`, `size_class`, `expected_size_class`, `wake_source`, timestamp)
chứa lone surrogate hoặc ký tự control/format/separator (newline,
tab, zero-width, bidi control) bị reject `invalid_string:<field>`
(timestamp: `invalid_timestamp:<field>`) → invalid exit 2, không bao
giờ clean và không crash khi in report.

`wake_source` whitelist fail-closed theo nhóm: nhóm A chỉ clean khi
wake là pointer/Muse Connection và không chứa dấu hiệu
cron/hook/scheduled/fallback/unknown/poll/signal/GitHub/watch/manual/
chat (cron giữ cờ `cron_confounder`, còn lại `wake_source_mismatch`);
nhóm B chỉ clean với nguồn legacy cron/hook/signal/scheduled/fallback/
poll/watch, wake pointer ở nhóm B là `wake_source_mismatch`, nguồn
không nhận diện được là `unknown_wake_source` ở cả hai nhóm. Thứ tự đảo (claim trước assign, progress trước
claim, done trước progress, checkpoint trước assign) bị gắn cờ
`timestamp_reversed:*` và loại khỏi thống kê.

## Phân loại và thống kê

Mỗi mẫu nhận một trong ba trạng thái:

- `clean`: đúng schema, không cờ confounder nào.
- `confounded`: đúng schema nhưng có ít nhất một cờ trong `flags`.
- `invalid`: sai schema, liệt kê trong `errors`.

Thống kê theo nhóm chỉ tính trên mẫu `clean`: `assign_to_claim`,
`pointer_to_claim` (chỉ nhóm A có số; nhóm B trả `median_s: null`) và
`claim_to_first_progress`, mỗi metric gồm `n`, `median_s`, `max_s`.

## Verdict

- Có mẫu `invalid` → `verdict.status = "invalid_samples"`, không kết
  luận, CLI exit 2.
- Ít hơn 5 mẫu clean ở bất kỳ nhóm nào (`--min-clean`, mặc định 5) →
  `verdict.status = "insufficient"`, `winner: null`. Validator từ chối
  tuyên bố thắng khi chưa đủ mẫu sạch, kể cả khi median lệch rõ.
- Đủ mẫu clean cả hai nhóm **và** metric chính `assign_to_claim` tồn
  tại đủ sàn ở cả hai nhóm (median khác `null`) → `conclusive`,
  winner theo median `assign_to_claim` của mẫu clean (metric chung duy
  nhất hai nhóm đều có; `pointer_to_claim` của nhóm A báo riêng để
  đọc kèm). Thiếu metric chính thì `insufficient`, không kết luận.

## Cách chạy

```bash
python3 tools/agents/wake_trial/validate_wake_trial.py samples.json
python3 tools/agents/wake_trial/test_validate_wake_trial.py
```

Exit code: 0 = có báo cáo (kể cả `insufficient`), 2 = có mẫu
`invalid`, 3 = đầu vào malformed.

## Giới hạn

- Validator chỉ đo mẫu được cấp; nó không tự thu thập mẫu từ GitHub,
  không sửa protocol/acceptance và không tuyên bố kết quả production.
  Kết luận trial chỉ có giá trị khi mẫu đầu vào đầy đủ, trung thực
  (duplicate/card/idle ghi thật) và đạt sàn mẫu clean mỗi nhóm.
- `size_mismatch` chỉ phát hiện khi mẫu ghi `expected_size_class`;
  người thu mẫu phải ghi kỳ vọng của Lead vào trường này.
- Overhead: thuần Python stdlib, không request mạng; đo local trong
  DONE của event giao việc này.
