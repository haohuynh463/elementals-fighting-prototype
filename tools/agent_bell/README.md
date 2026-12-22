# Agent bell helper — canonical source (Issue #141, HP-1..HP-4)

Helper ép buộc CLAIM/DONE/BLOCKED/NEEDS_HELP/PR + chuông
`agent-events-platform` qua một đường duy nhất. Version 1.1.0.
Đây là canonical source trong repo; bản local đang dùng của Dev-Platform
(`~/workspace/agent-bell-helper/agent_bell.py`) đồng bộ từ đây sau merge.
Không rollout worker khác trong event này.

## Cách gọi

```bash
python3 tools/agent_bell/agent_bell.py claim --issue <N> --event-id <event_id> --body-file <file> --wake-source <hook-60s|cron|manual>
python3 tools/agent_bell/agent_bell.py done  --issue <N> --event-id <event_id> --body-file <file> --wake-source <...>
python3 tools/agent_bell/test_agent_bell.py   # mock, không ghi GitHub
```

Body bắt buộc chứa marker `[Dev-Platform] CLAIM|DONE|BLOCKED|NEEDS_HELP|PR`
và `event_id`.

## HP-1: dedupe/verify không quét toàn thread

- Dedupe: 1 request lấy comment count của Issue, rồi chỉ đọc các trang
  cuối phủ cửa sổ `RECENT_WINDOW = 30` comment (`per_page = 5` để tránh
  Composio `data_preview` truncation). Số request dedupe ≤ 7, hằng số
  theo độ dài thread (trước đây: quét từ trang 1, ~100 request trên
  thread 500 comment).
- Verify: 1 request lấy đúng comment theo id
  (`GITHUB_GET_AN_ISSUE_COMMENT`), không quét thread.
- Kết quả/log ghi `phases`: `dedupe`, `bell_precheck`, `post`, `bell`,
  `verify_comment`, `verify_bell` — mỗi pha `ms` + `requests` đo thật.

## HP-2: chống trùng ngoài cửa sổ + fail-closed

- Duplicate trong cửa sổ 30 comment: dedupe theo marker + `event_id`,
  smaller-id-wins, giữ nguyên semantics CLAIM đầu tiên thắng.
- Duplicate cũ ngoài cửa sổ: bắt bằng (a) `comment_id` trong state local,
  (b) bell `EVENT.txt`: claim sau khi bell đã `done` cùng `event_id` bị
  chặn (`already-done`); bell đã ở đúng milestone mà comment ngoài cửa
  sổ và state local không biết → fail-closed exit 5
  `blocked-outside-window`, không post trùng.
- Giới hạn còn lại: duplicate cũ ngoài cửa sổ, bell đã chuyển sang
  milestone/event khác và state local mất — helper không thấy comment cũ.
  Biện pháp bù: state local + bell là hai nguồn bền; trường hợp mất cả
  hai phải đối chiếu thủ công trên Issue trước khi chạy lại.
- Truncation (`data_preview`) hoặc API lỗi: raise trước khi post,
  fail-closed, không đăng trùng.
- Test mock thread 600 comment: dedupe 7 request, verify 1 request;
  ca âm duplicate ngoài cửa sổ và claim-after-done qua bell.

## Quy trình ép buộc

1. `flock` suốt thao tác; lượt trùng thấy comment/state của lượt thắng.
2. Dedupe cửa sổ đuôi + bell precheck như trên.
3. Post comment qua Composio MCP (không nhúng secret), ghi state từng phần.
4. Chuông `EVENT.txt` trên `agent-events-platform`, message
   `agent-event platform <claim|done|blocked|needs-help|pr> issue-<N>`.
5. Verify comment id + bell head/message rồi mới `complete`.
6. `done` chặn (exit 3) nếu thiếu claim hoàn chỉnh + bell_claim.
7. Chuông lỗi sau post: exit 4 `bell-pending`, chạy lại bổ sung chuông.
