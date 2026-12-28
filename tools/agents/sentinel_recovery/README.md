# Sentinel recovery gate (`tools/agents/sentinel_recovery/`)

Fail-closed validator cho evidence wake/recovery theo vai (Issue #259).
Policy canonical: `docs/agents/sentinel-reboot-deadman.md`. Câu hỏi máy
trả lời: vai này đã được tắt cron fallback chưa? Chỉ khi canary reboot
thật đạt (Sentinel autostart sau boot, chain gắn reboot:
`start -> exit` tại/trước `reboot_at` rồi `next start` tại/sau
`reboot_at` và khớp đúng `sentinel.started_at`,
không gap bất thường >300 giây, mọi mốc
`reboot_at`/`boot_at`/`started_at`/chain không ở tương lai so
`evaluated_at`, pickup event thật <=60 giây, `duplicate_attempts =
missed_events = card_count_routine = 0`) và mọi check hiện tại đều
`pass`. Thiếu bằng chứng là `unknown`, không phải PASS. Chain cổ
(không gắn reboot hiện tại) hoặc mốc tương lai là `fail`, không allow.

## Chạy

```bash
python3 tools/agents/sentinel_recovery/recovery.py validate \
  --input evidence.json \
  --expected-role Dev-Platform --expected-fence 1 \
  --request disable-cron-fallback
python3 -m unittest tools/agents/sentinel_recovery/test_recovery.py
```

- Output luôn đúng một dòng JSON. Exit `0`: `status=pass` (với
  `--request disable-cron-fallback`: `allow_disable_cron_fallback=true`).
  Exit `1`: gate `fail`/`unknown`, không được tắt cron. Exit `2`:
  evidence malformed, `{"status":"malformed","error":"<code>",...}`
  (kể cả input UTF-8 hỏng: `error=invalid_utf8`, không traceback).
- `--request disable-cron-fallback` **bắt buộc** `--expected-role` +
  `--expected-fence` khớp evidence và `deadman.owner` non-null
  (quyết định fail-closed của Lead sau QA FAIL PR #303). Thiếu bất kỳ
  mục nào: check tương ứng `unknown`, `allow_disable_cron_fallback=
  false`, exit `1`. Ngay cả `validate` thường, `allow_disable_cron_
  fallback` cũng không bao giờ `true` khi thiếu binding vai/fence/owner.
- Validate/dry-run là **zero-write**: không ghi file, không đổi cron/hook/
  Sentinel, không đọc hay in secret/token. Quyết định dead-man trong
  output (`deadman.action`: `none|ping|escalate|suppressed_duplicate|
  unknown`) chỉ là quyết định tính từ state; validator không gửi gì.
  Dead-man ngoài VM chưa wiring (`external_wired=false`), xem residual
  trong policy doc.

## Evidence schema (v1, đúng key, `null` = chưa có bằng chứng)

```json
{
  "schema_version": 1,
  "role": "Dev-Platform",
  "fence": 1,
  "evaluated_at": "2026-12-27T23:00:00+07:00",
  "cron_fallback": {"enabled": true, "interval_minutes": 15,
    "last_run_at": "2026-12-27T22:57:00+07:00",
    "next_run_at": "2026-12-27T23:12:00+07:00"},
  "hook": {"enabled": true, "interval_seconds": 60,
    "last_poll_at": "2026-12-27T22:59:30+07:00"},
  "sentinel": {"autostart_after_boot": true,
    "boot_at": "2026-12-27T22:01:00+07:00",
    "started_at": "2026-12-27T22:01:20+07:00",
    "last_heartbeat_at": "2026-12-27T22:59:40+07:00",
    "chain": [{"kind": "start", "at": "2026-12-27T21:58:00+07:00"},
              {"kind": "exit", "at": "2026-12-27T22:00:40+07:00"},
              {"kind": "start", "at": "2026-12-27T22:01:20+07:00"}]},
  "canary": {"reboot_at": "2026-12-27T22:01:00+07:00",
    "event_id": "platform-reboot-canary-1", "pickup_seconds": 42,
    "duplicate_attempts": 0, "missed_events": 0, "card_count_routine": 0},
  "ack": {"event_id": "platform-reboot-canary-1",
    "assigned_at": "2026-12-27T22:02:00+07:00",
    "ack_at": "2026-12-27T22:02:42+07:00", "ping_count": 0,
    "escalation_count": 0, "last_escalated_event_id": null},
  "deadman": {"external_wired": false, "owner": "Dev-Platform",
    "ack_threshold_seconds": 60, "ping_interval_seconds": 300,
    "max_pings": 2, "max_escalations": 1}
}
```

Quy tắc chặt: `schema_version` phải là int thật bằng `1` (float `1.0`,
string, list, dict, bool đều malformed); `role` thuộc 5 vai canonical;
`fence` int >=1 (bool bị reject); mọi timestamp ISO-8601 có timezone;
chain `kind` thuộc `start|heartbeat|exit` và không giảm dần; số đếm
không âm; extra/missing key, NaN/Infinity, duplicate JSON key, symlink
input, UTF-8 hỏng đều malformed (exit `2`, một dòng JSON).
`canary`/`ack` có thể `null` (chưa có bằng chứng -> `unknown`, gate
đóng). `ack.ping_count`/`ack.escalation_count` bằng `null` là chưa có
bằng chứng: dead-man trả `action=unknown`, không suy thành `0` để
ping/escalate. `deadman.owner=null` là `unknown`, không allow tắt cron.
