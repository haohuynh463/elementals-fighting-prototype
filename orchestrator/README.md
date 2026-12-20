# Orchestrator tối thiểu (legacy)

> **LEGACY/ARCHIVE — không dùng làm chỉ thị vận hành hiện tại.**
> Thư mục `orchestrator/` là bản điều phối tối thiểu cũ và xung đột quy tắc
> hiện tại (mọi thao tác GitHub của đội qua Composio MCP). Chỉ thị hiện tại:
> `AGENTS.md`, `CONTRIBUTING.md`, `docs/ROADMAP.md` ở gốc repo và STATUS
> Issue #15 trên GitHub. Không xóa code/tài liệu legacy trong PR docs-sync
> Issue #80.

Điều phối nhiều AI agent làm game mà không trùng việc, không sửa cùng file,
và bàn giao được khi một agent hết quota hoặc bị ngắt. Chỉ dùng Python stdlib;
trạng thái nằm trong SQLite cục bộ (`orchestrator/state.db`, đã git-ignore).
GitHub Issues là nguồn sự thật cho danh sách việc; Orchestrator chỉ quản lý
ai đang giữ việc nào, trong bao lâu, khóa file nào, quota còn bao nhiêu.

## Khái niệm

- **Task**: một GitHub Issue (`issue-<số>`) hoặc việc thủ công. Trạng thái:
  `queued` → `claimed` → `done` / `blocked` / quay lại `queued`.
- **Lease**: quyền giữ task có thời hạn (mặc định 30 phút). Agent phải
  `heartbeat` để gia hạn; lease hết hạn thì task tự quay về hàng đợi và
  khóa file bị gỡ, agent khác nhận tiếp được.
- **File lock**: chỉ agent đang giữ task mới khóa được file; hai task không
  khóa trùng một file (ví dụ `project.godot`, scene chính).
- **Quota**: ghi % quota còn lại của từng agent. Dưới ngưỡng mềm 15% thì
  agent không nhận việc mới, phải bàn giao thay vì chết giữa chừng.
- **Handoff**: khi hết quota/bị ngắt, tạo `HANDOFF.md` + `HANDOFF.json`
  (Issue, branch, commit gần nhất, việc đã xong, test hỏng, bước tiếp theo,
  file đang khóa), gỡ lease, đưa task về hàng đợi, agent vào `cooldown`.

## Lệnh

```bash
cd orchestrator
python3 orchestrator.py init
python3 orchestrator.py sync-issues --owner haohuynh463 --repo elementals-fighting-prototype
python3 orchestrator.py register dev-1 --role dev
python3 orchestrator.py quota dev-1 80
python3 orchestrator.py claim dev-1                 # nhận việc ưu tiên cao nhất
python3 orchestrator.py claim dev-1 --task issue-1  # hoặc nhận việc cụ thể
python3 orchestrator.py lock dev-1 issue-1 scripts/main.gd project.godot
python3 orchestrator.py heartbeat dev-1 issue-1
python3 orchestrator.py finish dev-1 issue-1 --status done
python3 orchestrator.py handoff dev-1 issue-1 --reason quota \
    --done "đã cấu hình SDK" --next "ký APK" --branch fix/android --commit <sha>
python3 orchestrator.py expire                      # quét lease hết hạn
python3 orchestrator.py status                      # báo cáo; thêm --json cho máy đọc
```

`sync-issues` gọi GitHub REST API công khai; đặt biến môi trường
`GITHUB_TOKEN` nếu cần giới hạn API cao hơn (không commit token vào repo).

## Quy trình một vòng việc

1. Lead tạo Issue trên GitHub, ghi rõ phạm vi file được phép sửa.
2. `sync-issues`, agent `register` + báo `quota`, rồi `claim`.
3. Agent `lock` các file sẽ sửa, làm trên branch/worktree riêng,
   `heartbeat` định kỳ.
4. Xong: mở Pull Request, `finish --status done`. Hết quota/bị chặn:
   `handoff` để agent khác đọc `HANDOFF.md` và `claim` tiếp, không đọc lại
   toàn bộ lịch sử.
5. QA kiểm tra độc lập trước khi merge; không tự merge PR của chính mình.

## Test

```bash
python3 -m unittest discover -s orchestrator/tests -v
```

## Giới hạn bản tối thiểu

- Một máy, một file SQLite; chưa có daemon/webhook, `expire` chạy khi gọi
  lệnh bất kỳ (mọi lệnh đều quét lease hết hạn trước).
- Quota do agent/Lead tự báo bằng lệnh `quota`, chưa tự đọc từ nhà cung cấp.
- Chưa tự tạo branch/worktree hay gọi agent; bước sau mới gắn Lead/Dev/QA thật.
