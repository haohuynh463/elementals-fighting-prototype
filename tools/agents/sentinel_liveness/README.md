# Sentinel liveness ledger (Issue #259)

Dev-Gameplay pilot spec canonical + implementation, event
`gameplay-sentinel-liveness-ledger-pilot-20261227-1652`, dựng từ main
`696f245c64f7748f81273726a174c167959802b7`. Spec đầy đủ (event model,
strict validation, append/rotation, live decision, hook 60 giây) ở
`docs/agents/sentinel-liveness-ledger.md` — spec là nguồn sự thật.

## Chạy

```bash
python3 tools/agents/sentinel_liveness/test_ledger.py
python3 tools/agents/sentinel_liveness/ledger.py validate \
  --path /path/to/gameplay.jsonl
python3 tools/agents/sentinel_liveness/ledger.py assess \
  --path /path/to/gameplay.jsonl --now 2026-12-27T16:00:50+07:00
```

CLI in đúng một dòng strict JSON; `assess` exit `0` khi live, `2` khi
not-live/corrupt (kể cả `--now` naive — fail-closed, không traceback).
`validate` exit `0` chỉ khi ledger tồn tại, non-empty và chain valid;
ledger thiếu/rỗng/corrupt (kể cả field list/dict unhashable như
`event_type: ["started"]`) đều một dòng JSON `ok=false` exit `2`.

## API chính (`ledger.py`)

- `validate_record(record)` — exact field set theo `event_type`,
  strict type/miền/timestamp, không coercion (bool/float/NaN/huge/
  numeric-string/naive đều `LedgerError`).
- `append_record(path, record, max_bytes=4194304, retention=4)` —
  validate + chain-check + append nguyên dòng dưới `flock` liên tiến
  trình, `fsync` trước khi nhả khóa; mọi lỗi đều zero-write. Rotation
  chỉ tại biên run, không xóa archive còn bằng chứng gap/event chưa
  ack.
- `cap_status(path, max_bytes=4194304)` — trạng thái size cap segment
  hiện tại (`size_bytes`/`headroom_bytes`/`utilization`/`warning`);
  `warning=True` từ 80% cap (`CAP_WARNING_RATIO`) để segment sắp đầy
  không im lặng (Issue #315 Flex: cap cũ 262144 đầy giữa run,
  262046B/931 records). Cap mặc định 4MiB, retention giữ nguyên 4;
  ledger cũ dưới cap mới không cần xóa/rotate tay.
- `read_ledger(path, retention=4)` — nối archive cũ→mới; corrupt/
  truncated tail ném `LedgerCorrupt` kèm `valid_prefix_records`.
- `assess_liveness(path, now, probe=None)` — live decision máy đọc:
  chỉ live khi chain valid + run active + heartbeat `<= 90` giây +
  supervisor/child đúng process identity còn sống + không gap bất
  thường chưa ack + không restart loop. Còn lại not-live kèm
  `reason`/`escalate`/`hook_action` xác định.
- `process_identity(pid)` / `default_probe(pid, identity)` — identity
  `<boot_id>:<start_ticks>` từ `/proc` chống PID reuse; nền tảng
  không có `/proc` trả `None`/False (fail-closed).

## Test

52 test fault-injection trong `test_ledger.py`: kill child, timeout
restart, event exit + restart + ack, VM restart gap, corrupt/truncated
ledger, duplicate supervisor (đua 8 tiến trình), heartbeat stale/hung,
PID reuse, restart loop/backoff, rotation/size cap/retention (gồm Flex-sized ledger >262144B
restart append ở cap mặc định 4MiB, cap warning 80% trong assess,
rotation sau exit),
concurrent append, malformed record mọi seam (gồm list/dict
unhashable mọi field + CLI/append fail-closed zero-write), process
identity thật,
CLI một dòng JSON.

## Residual

Autorestart/hook (event `gameplay-sentinel-restore-20261228-0809`):
timeout backoff cap 0 giây, supervise tự restart sau exit 3 không
wake AI; hook gọi `hook-check.sh` enforce trước signal, stale >90
giây restart/escalate. Wiring qua `watchdog.py` (writer duy nhất,
event `gameplay-liveness-wiring-20261227-2358`): supervise ghi
started/heartbeat<=30s/exited/restarted+gap/backoff, ack ghi acked,
hook `check` assess read-only trước signal; `--ledger-mode shadow`
mặc định (log-only, Gameplay shadow-canary trước), `enforce` opt-in
từng vai. Chưa enforce toàn đội, không cài cho Flex, hook wake không
tự chứng minh live, cron fallback giữ bật. Rollout chỉ sau QA PASS
exact-head + merge main SHA + sync/canary từng vai theo Lead giao.
`official_percent` vẫn null/NOT_PUBLISHABLE; không merge PR #200/#293
bằng việc này.
