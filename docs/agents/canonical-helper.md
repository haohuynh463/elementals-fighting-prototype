# Canonical helper + DONE validator (Issue #141)

docs_sync: updated

Event: `platform-p2-canonical-helper-done-validator-20261224-1922`.
Module thuần: `tools/lead_automation/agent_helper.py`, test:
`tools/lead_automation/test_agent_helper.py`. Không network
(`network_requests: 0`), không tự đoán giá trị thiếu.

## Vấn đề

Worker tự viết CLAIM / HEARTBEAT-PROGRESS / BLOCKED / DONE từ trí
nhớ nên trường bắt buộc hay thiếu: ACK+CLAIM ngắn không có
`target_files`/`ttl_deadline`, heartbeat rỗng, DONE thiếu
`acceptance_map`/`overhead` hoặc ghi placeholder. Lead/QA chỉ phát
hiện khi ping. Helper này đảo chiều: worker điền **structured
fields**, tool render comment đúng contract hoặc từ chối kèm mã
lỗi xác định.

## Contract

Trường chung mọi kind: `event_id`, `work_key`, `role`,
`target_files` (list không rỗng, không trùng), `ttl_deadline`
(ISO-8601 có timezone; timestamp naive bị từ chối).

| Kind | Trường bắt buộc thêm |
| --- | --- |
| `claim` | — |
| `heartbeat` | `progress`, `current_step`, `evidence`, `next_step`, `next_checkpoint_at`, `blocker` (`none` nếu không kẹt) |
| `blocked` | `blocker`, `evidence`, `impact`, `tried`, `proposed_solution`, `decision_needed_from_lead` |
| `done` | `pr`, `head_sha`, `ci`, `test_counts`, `duplicate_attempts`, `duplicate_sources`, `acceptance_map`, `overhead`, `docs_sync` (+ `docs_sync_reason` khi `not_required`) |

DONE validator kiểm thêm: `pr` là số dương hoặc URL `/pull/<n>`;
`head_sha` hex 7–40 ký tự; `ci.conclusion == "success"` và
`passed == total > 0`; `test_counts` từng suite `passed == total
> 0`; `duplicate_attempts > 0` bắt buộc có `duplicate_sources`,
`= 0` bắt buộc rỗng; `acceptance_map` không rỗng, giá trị không
placeholder; `overhead` là dict số đo thật
(`latency_ms`/`requests`/`token_proxy`, không âm, không bool,
không chuỗi placeholder như `TBD`); `docs_sync` chỉ `updated` hoặc
`not_required` kèm lý do đủ dài.

Context tùy chọn: `current_fence` (field `fence` nhỏ hơn →
`stale_fence`, thiếu → `missing_field:fence`) và `seen_events`
(cùng `event_id` + cùng kind đã render → `duplicate_event`; khác
kind, ví dụ DONE sau CLAIM, là lifecycle bình thường).

Mã lỗi xác định, ví dụ: `missing_field:<name>`,
`whitespace_only:<name>`, `placeholder_value:<name>`,
`malformed_timestamp:<name>=...`, `unknown_role:<role>`,
`empty_target_files`, `duplicate_target_file:<path>`,
`overhead_placeholder:...`, `overhead_unmeasured:<key>=...`,
`ci_not_success:...`, `stale_fence:fence=<n>:current=<m>`,
`duplicate_event:<kind>:<event_id>`. `render_comment` raise
`ValueError` chứa các mã này; comment không hợp lệ không bao giờ
được render.

## Dùng

```bash
python3 tools/lead_automation/agent_helper.py --dry-run
python3 tools/lead_automation/agent_helper.py --benchmark
python3 tools/lead_automation/agent_helper.py --checksum
python3 tools/lead_automation/agent_helper.py --input fields.json
# fields.json: {"kind": "done", "fields": {...}, "context": {...}}
python3 tools/lead_automation/test_agent_helper.py
```

## Fault-injection đã phủ

Whitespace-only, malformed timestamp (kể cả naive), heartbeat
rỗng/thiếu schema, DONE thiếu acceptance, overhead placeholder /
unmeasured / thiếu key, stale fence, duplicate event, CI failure
hoặc passed < total, head_sha sai, test_counts lệch,
duplicate_attempts/sources không nhất quán, docs_sync sai hoặc
`not_required` thiếu lý do, target_files rỗng/trùng, role/kind lạ.
Comment hợp lệ cho cả 4 kind render đúng chữ ký vai
(`Dev-Platform`, `Dev-Gameplay`, `Dev-Presentation`, `QA`,
`Character/Content`).

## Giới hạn / residual

- Đây là validator/renderer thuần; đăng comment + phát chuông
  `agent-events-<role>` vẫn thuộc canonical bell helper
  (`tools/agent_bell/agent_bell.py`). Wiring validator này vào bell
  helper/watchdog là slice riêng — chưa tuyên bố enforcement
  production.
- Workflow `lead-automation.yml` liệt kê test tường minh và chưa
  gồm `test_agent_helper.py`; thêm vào CI cần slice chạm workflow
  (ngoài target_files của event này). Test chạy local + QA chạy
  exact-head độc lập.
- Không deploy/trial/pilot/rollout trong slice này; process
  FAIL/pilot FAIL/breaker gate vẫn mở.

- PR body phải chứa field docs-sync dạng một dòng riêng đúng
  `docs_sync: updated` (hoặc `docs_sync: not_required` kèm
  `docs_sync_reason` cụ thể); dạng bullet kèm chú thích trong ngoặc
  không được gate parse và làm job `docs-sync` fail dù tài liệu thật
  đã cập nhật (PR #191, head `ea193c1`, run `51586449912`). Khi docs
  thật nằm trong target_files được giao nhưng file README mà mapping
  gate đòi hỏi nằm ngoài target_files, dùng `not_required` kèm lý do
  nêu rõ docs đã cập nhật ở đâu (pattern PR #190; PR #191 head
  `533b08d` với `updated` vẫn fail mapping).

## Máy ép thẻ phê duyệt/bootstrap (Issue #141)

Event: `presentation-approval-card-bootstrap-guard-20261226-0626`.
Điểm ép: `tools/agent_bell/bootstrap_sync.py` (test
`tools/agent_bell/test_bootstrap_sync.py`, lớp
`ApprovalCardGuardTest`). Owner slice: Dev-Presentation; owner helper
canonical: Dev-Platform. Hạn/review: incident thẻ chỉ đóng sau QA
verdict PASS exact-head + sync deployed checksum của bản guard này
(event sync riêng do Lead giao, tối đa một thẻ, báo trước trên Issue);
rà lại ở mỗi lần bump version helper/manifest.

Ba thẻ phê duyệt gần nhất sinh từ `bootstrap_sync.py --check-only`
chạy lặp ở lượt song song, trong khi quy tắc tối đa một thẻ mới chỉ
advisory. Guard biến quy tắc thành máy ép tại nguồn:

- **Khoá dedupe lượt song song:** `.bootstrap-sync.lock` trong thư mục
  deployed; lượt thứ hai exit 2 `duplicate_run_in_progress` trước mọi
  fetch/write nên không sinh thẻ thứ hai. Lock quá 120 giây là stale
  và được reclaim một lần.
- **Từ chối chạy lại khi đã khớp:** sau lượt `verified`/`synced`,
  version + sha256 từng file ghi vào `.bootstrap-sync-state.json`.
  Lượt check-only/apply sau đó mà file local còn khớp checksum đã ghi
  bị từ chối tại nguồn, trả `already_verified` kèm bằng chứng
  version/checksum local — không fetch, không chạy lại lệnh đặc quyền
  chỉ để re-verify, không thẻ. File local lệch checksum thì không
  được hưởng từ chối này.
- **Ngân sách thẻ tối đa 1/đợt:** lượt thật sự phải fetch/write tiêu
  một thẻ, ghi `card_count` vào state + audit append-only
  `.bootstrap-sync-audit.jsonl` trước khi fetch (lượt fail cũng đã
  tiêu thẻ, không retry thành thẻ thứ hai). Cần thẻ thứ hai trong
  cùng đợt thì exit 2 `card_budget_exceeded` (BLOCKED) thay vì sinh
  thẻ mới. Đợt mới chỉ khi Lead giao event sync mới và báo trước:
  `--force --new-batch`.

Fault-injection đã phủ (A1–A3): lock tươi của lượt song song (fetch
0 lần), lock stale reclaim, repeat check-only + apply khi deployed
đã khớp v1.4.4 (fetch 0 lần, `card_count` giữ 1), `--force` cần thẻ
thứ hai bị chặn, file deployed bị sửa lệch checksum bị chặn tới khi
mở đợt mới, lượt đầu fail vẫn tiêu thẻ duy nhất. Chưa tuyên bố
incident đóng trước QA PASS exact-head + bằng chứng sync deployed;
`CANONICAL_MANIFEST.json` refresh theo checksum mới của
`bootstrap_sync.py`/`test_bootstrap_sync.py` thuộc event sync
deployed sau merge (ngoài target_files của slice này).

## Issue #259 additions

Canonical helper recognizes Flex (`[Flex]`, `agent-events-flex`), provides
lightweight ACK/CLAIM derivation + segment timestamps and the anti-card
route allowlist preflight (`route_decision`/`card_incident_trace` in
`tools/agent_bell/agent_bell.py`). Flex prompt (`flex_worker`) exact bytes
are pinned from main `696f245` (PR #294 merged) in
`docs/agents/prompt-registry.json` with
`pin_status=pinned_exact_bytes_pending_rollout_metadata`: consumer/validator
recognise the 7-role set, but Flex start/payload stay fail-closed until
rollout/metadata are chốt — not canonical/ready/canary.
