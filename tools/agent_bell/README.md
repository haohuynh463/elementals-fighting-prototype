# Agent bell helper — Dev-Platform (Issue #75 pilot, canonical source Issue #141)

Helper cố định ép buộc quy trình CLAIM/DONE/BLOCKED/NEEDS_HELP/PR + chuông
`agent-events-platform` đi qua một đường duy nhất. Version 1.1.0.
Đây là canonical source trong repo; bản local đang dùng của Dev-Platform
(`~/workspace/agent-bell-helper/agent_bell.py`) đồng bộ từ đây sau khi PR
được QA PASS exact-head và Lead merge. Không rollout worker khác trong
event sửa pagination (Issue #141, HP-3).

## Cách gọi

```bash
H=tools/agent_bell/agent_bell.py   # hoặc bản local đã đồng bộ
python3 $H claim      --issue <N> --event-id <event_id> --body-file <file> --wake-source <cron|hook-60s|manual>
python3 $H done       --issue <N> --event-id <event_id> --body-file <file> --wake-source <...>
python3 $H blocked    --issue <N> --event-id <event_id> --body-file <file>
python3 $H needs-help --issue <N> --event-id <event_id> --body-file <file>
python3 $H pr         --issue <N> --event-id <event_id> --body-file <file>
python3 $H blocked    --issue <N> --event-id <event_id> --dry-run   # chỉ in kế hoạch
python3 tools/agent_bell/test_agent_bell.py                          # test mock, không ghi GitHub
```

Body bắt buộc chứa marker `[Dev-Platform] CLAIM|DONE|BLOCKED|NEEDS_HELP|PR`
và `event_id` — helper từ chối nếu thiếu.

## Dedupe/verify bị chặn hằng số (HP-1, Issue #141)

Bản cũ quét toàn bộ comment thread từ trang 1 với `per_page: 5` để
dedupe và verify; trên thread dài (Issue #141 đã ~490 comment) chính
helper gây ACK/CLAIM trễ. Từ 1.1.0:

1. **State local trước**: record `<event_id>:<action>` trong `state.json`
   (và record `done` khi claim) chặn duplicate kể cả khi comment gốc cũ
   hơn cửa sổ đọc, trên máy đã ghi record đó.
2. **Cửa sổ `since` bị chặn**: dedupe chỉ đọc comment từ `--since`
   (mặc định `now - --dedupe-window-hours`, mặc định 6 giờ; caller nên
   truyền thời điểm assignment để bao phủ event cũ hơn), tối đa
   `--dedupe-max-pages` trang (mặc định 10) × `--dedupe-per-page`
   (mặc định 20) — số request không phụ thuộc độ dài thread.
   Semantics giữ nguyên: CLAIM đầu tiên (id nhỏ nhất trong cửa sổ/state)
   thắng, duplicate cùng `event_id` bị dedupe, claim sau DONE bị chặn.
3. **Verify theo id**: verify comment bằng một request
   `GITHUB_GET_AN_ISSUE_COMMENT`, không quét lại thread.
4. **Fail-closed**: cửa sổ vượt cap trang, Composio trả
   `data_preview` bị truncation, hoặc API lỗi trong pha dedupe →
   helper dừng với lỗi, không đăng comment trên dữ liệu dedupe dở dang.
   Cách gỡ: thu hẹp `--since` hoặc tăng `--dedupe-max-pages` có chủ đích.
5. **Đo overhead**: result/log ghi `phases` (số request + ms từng pha
   dedupe/post/bell/bell_ring/verify), `total_requests`, `dedupe_since`.

Giới hạn còn lại (HP-2): duplicate nằm ngoài cửa sổ `since` **và** không
có trong state local (máy mới/state mất) sẽ không bị phát hiện bởi pha
dedupe. Biện pháp bù: state local + bell `EVENT.txt` + truyền `--since`
theo thời điểm assignment; không khôi phục quét toàn thread.

Test mock thread 601 comment (600 cũ + 1 CLAIM gần) chứng minh dedupe
1 request, verify 1 request, tổng 7 request; kèm ca âm duplicate cũ
ngoài cửa sổ bị chặn bởi state, truncation fail-closed, vượt cap
fail-closed (`test_agent_bell.py`, 18/18).

## Quy trình ép buộc

1. Khóa file (`flock`) suốt thao tác: hai lượt song song chỉ một thắng,
   lượt còn lại thấy comment/state của lượt thắng và thoát `duplicate: true`.
2. Dedupe theo marker + `event_id` như trên (smaller-id-wins).
3. Post comment qua Composio MCP (đường đã xác nhận; không nhúng secret),
   ghi state từng phần ngay sau khi post.
4. Phát chuông: cập nhật `EVENT.txt` trên nhánh `agent-events-platform`
   (`role/event/issue/event_id/at`), commit message
   `agent-event platform <claim|done|blocked|needs-help|pr> issue-<N>`.
   Nếu chuông đã đúng event thì không rung lại.
5. Verify comment ID (get-by-id) lẫn bell head/message rồi mới `complete`.
6. `done` bị chặn (exit 3) nếu state không có claim hoàn chỉnh + bell_claim;
   `--allow-bootstrap` chỉ dùng khi CLAIM có trước helper và được ghi log.
7. Comment đã post nhưng chuông lỗi: exit 4 `bell-pending`, chạy lại cùng
   lệnh sẽ bổ sung chuông, không post comment trùng.

## State / log

- `state.json` — record theo `<event_id>:<action>`: comment_id/time/url,
  bell_sha/time, status. Mặc định cạnh file helper; `--state-dir` để đổi
  (bản local giữ state/log riêng, không commit state/log vào repo).
- `log.jsonl` — append-only: ts, helper_log_id, event_id, issue, action,
  comment/bell evidence, wake_source, duplicate, phases, lỗi.
  Không secret/token.

## Giới hạn

- Chỉ Dev-Platform; chưa cài cho Gameplay/Presentation/Content/QA.
- Không tự sửa prompt/hook/cron/daemon; việc đó cần xác nhận trực tiếp
  từng tài khoản.
- Mọi CLAIM/DONE/BLOCKED phải qua helper và báo `helper_log_id` + bell
  commit/time trong báo cáo.
