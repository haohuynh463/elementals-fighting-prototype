# Freeze trial manifest + pilot 20 protocol

Issue #259, event `content-freeze-trial-manifest-pilot20-20261226-1730`,
work_key `content:trial:freeze-manifest-pilot20:v1`. Machine-readable
manifest: `docs/agents/trial-freeze-manifest-pilot20.json`; validator:
`tools/agents/trial_freeze/trial_freeze_validator.py`.

Trạng thái đóng gói: `frozen_not_started`, mode bình thường, sentinel
tắt, `official_percent` vẫn `null`. Tài liệu này **không** chạy trial
hay pilot, không tự verdict, không tự merge, không merge PR #200.

## Điều kiện bắt đầu (start gate)

Chỉ bắt đầu sau khi đủ cả năm điều kiện, ghi trong một comment kích hoạt
của Lead: critical QA PASS độc lập, merge, deployed sync, canary, và
comment kích hoạt của Lead. Thiếu bất kỳ điều kiện nào thì không giao
mẫu trial/pilot nào.

## Freeze tại kích hoạt

Trước mẫu đầu tiên, Lead ghi vào manifest/comment kích hoạt:
`exact_head` (40-hex), `main_sha` (40-hex), `tool_checksums_sha256`
(sha256 từng tool/helper dùng trong trial/pilot), `frozen_at`, và số
mẫu sạch bắt buộc của phase `trial_unknown` (số nguyên `>= 1`). Đổi bất
kỳ giá trị freeze nào sau mẫu đầu tiên làm mất hiệu lực streak hiện tại
và bắt buộc freeze lại từ đầu.

## Hai phase

1. `trial_unknown`: nội dung assignment không biết trước; số mẫu sạch
   bắt buộc chốt tại kích hoạt như trên.
2. `pilot_20`: đúng **20 mẫu sạch liên tiếp**, nội dung assignment
   không biết trước. Một mẫu bẩn reset streak về 0.

## Mẫu (sample record)

Mỗi mẫu ghi: `sample_id` duy nhất trong phase, `role`, `event_id`,
`size_class` (`S`/`M`/`L`), `wake_source`
(`hook`/`cron_fallback`/`lead_pointer`/`watchdog`/`manual_lead`),
`sentinel_enabled: false`, `assignment_known_in_advance: false`, và các
mốc thời gian ISO-8601 có timezone: `assign_at`, `signal_at`,
`pointer_at`, `claim_at`, `first_progress_at`, `heartbeat_at[]`,
`done_at`, `lead_response_at` (phản hồi Lead đầu tiên sau DONE:
ACCEPT/PING/điều phối verdict), `verdict_at`. Kèm `duplicate_claims`,
`duplicate_prs`, `card_count_routine`, `continuation`, `breaker`,
`exact_head`, `main_sha`.

## Mẫu sạch

- Pickup `claim_at - assign_at <= 60` giây.
- Lead response `lead_response_at - done_at <= 60` giây.
- Mọi khoảng heartbeat `claim_at -> heartbeat_at[] -> done_at`
  `<= 300` giây.
- Timestamp đơn điệu:
  `assign <= signal <= pointer <= claim <= first_progress <= done <= verdict`
  và `done <= lead_response`.
- `duplicate_claims = 0`, `duplicate_prs = 0`,
  `card_count_routine = 0`, `continuation = clean`,
  `breaker = closed`, sentinel tắt, assignment không biết trước,
  `exact_head`/`main_sha` khớp freeze.

## Loại mẫu bẩn

Mẫu vi phạm bất kỳ điều kiện sạch nào là mẫu bẩn: bị loại khỏi streak,
reset streak liên tiếp về 0, và bắt buộc ghi lý do loại
(`pickup_over_threshold`, `lead_response_over_threshold`,
`heartbeat_gap_over_threshold`, `timestamps_not_monotonic`,
`duplicate_claim`, `duplicate_pr`, `routine_card`,
`continuation_not_clean`, `breaker_not_closed`, `sentinel_enabled`,
`assignment_known_in_advance`, `freeze_mismatch`,
`missing_or_invalid_field`, `unknown_size_class`, `unknown_wake_source`,
`duplicate_sample_id`). Không sửa ngược mẫu bẩn thành mẫu sạch; đính
chính chỉ được ghi thêm bằng chứng mới, mẫu vẫn bị loại.

## Tuyên bố FAIL

Deadline hạ tầng canonical: **2027-01-02T18:00:00+07:00**. Đây là lần
nới duy nhất (quyết định của Hào 21:16+07 ngày 27/12/2026, Lead ASSIGN
8122439983 trên Issue #259), từ 18:00 ngày 30/12/2026 thành 18:00 ngày
02/01/2027; đây là hạn cuối cùng, không nới thêm. Mốc trung gian muộn
nhất: 12:00 ngày 29/12/2026 critical PR #299/#300/#301 QA
PASS/merge/sync/canary + Flex/Content canary; 18:00 ngày 30/12/2026
freeze manifest/bắt đầu trial unknown; 18:00 ngày 31/12/2026 kết luận
trial/sửa lỗi; 18:00 ngày 01/01/2027 kết luận pilot 20 lượt đầu; 18:00
ngày 02/01/2027 pilot chạy lại nếu cần + QA chốt `official_percent`
hoặc FAIL. Xong sớm thì kéo mốc sớm, không dùng thời gian nới để mở
slice mới; emergency mode kéo dài tới hạn mới hoặc cổng PASS thật.

Nếu cổng không đạt trước **2027-01-02T18:00:00+07:00** thì tuyên bố
FAIL rõ ràng. FAIL **không** đổi deadline đó, không hạ ngưỡng
60/60/300 giây, không giảm 20 mẫu liên tiếp, và `official_percent` vẫn
`null` cho tới verdict PASS độc lập của QA trên exact-head. Validator
fail-closed với deadline cũ 2026-12-30 và mọi deadline sai khác.

## Ghi chú base/main (2026-12-26)

PR #266 mở trên base `c5797b1da9ffb886c019dea67fc7adf65613ea8e`; `main`
sau đó tiến tới `f4f70654378cd61e44ba05581e2a16fb97089483` (merge
PR #260). Protocol không đổi: `main_sha`/`exact_head` vẫn chỉ freeze tại
comment kích hoạt của Lead theo mục "Freeze tại kích hoạt" ở trên.

## Fail-closed F1-F4 (QA FAIL PR #266)

- **F1:** Trước kích hoạt (`frozen_not_started`) không mẫu nào sạch và
  pilot không thể pass. Chỉ khi manifest `activated` với freeze hợp lệ,
  `exact_head`/`main_sha` của mẫu là 40-hex khớp freeze và
  `assign_at` sau `frozen_at` thì mẫu mới có thể sạch.
- **F2:** Mọi object lồng nhau (`start_gate`, `freeze`, `phases[]`,
  `thresholds_seconds`, `sample_template` + `timestamps`,
  `clean_sample_rule`, `dirty_sample_exclusion`, `fail_declaration`)
  có allowlist khóa chính xác và giá trị rule được kiểm chứng đầy đủ;
  khóa lạ lồng nhau (kể cả `sentinel_enabled` lồng) bị từ chối.
- **F3:** Đọc JSON (`loads_strict`/CLI) từ chối duplicate key ở mọi
  cấp và `NaN`/`Infinity`.
- **F4:** Sai kiểu trả danh sách lỗi/mẫu bẩn thay vì crash; ngưỡng và
  bộ đếm là int nghiêm ngặt (không bool/float); `timestamps` của mẫu
  theo allowlist; `heartbeat_at` tăng nghiêm ngặt; ký tự
  control/surrogate trong `sample_id`/`role`/`event_id` làm mẫu bẩn.
- **Residual (QA FAIL 8093168517):** Tên field lạ/thiếu được escape
  (`\uXXXX`) trước khi vào chuỗi lỗi và CLI xuất JSON ASCII-escaped,
  nên khóa lạ chứa surrogate ở top-level hoặc lồng nhau (JSON
  `"\ud800"`) fail-closed với JSON đọc được và exit 2 thay vì crash
  encoder. `timestamps` phải khớp allowlist ISO-8601
  `YYYY-MM-DDTHH:MM[:SS[.fraction]]` kèm timezone `Z` hoặc
  `+/-HH:MM`; separator `X`/`_`/space, timestamp không timezone và
  offset không dấu hai chấm đều bị coi là bẩn/không hợp lệ.
