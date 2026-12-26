# Emergency sentinel loop (tới 18:00 30/12/2026)

Mục đích: cắt độ trễ giao/nhận việc trong emergency mode mà không tốn token
poll và không thay fix wake bền (MuseKnock/Connection/hook vẫn sửa song song).

## Cách chạy (mỗi AI, trong lượt dài của chính mình)

Khi idle/chờ CI/chờ QA, hoặc ngay sau DONE/verdict thay vì kết thúc lượt:

```bash
python3 sentinel.py --role <lead|gameplay|presentation|platform|qa|content> \
  --poll-seconds 20 --max-runtime-seconds 1500
```

- Script thường poll Atom GitHub 20s (ETag/304), stdout im lặng khi không đổi.
- Worker chỉ thức khi token vai mình trong `agent-status` đổi sang giá trị
  nonzero mới; Lead thức khi bất kỳ `agent-events-<role>` đổi head.
- Exit 0 = có event: xử lý ngay (CLAIM/ACCEPT/giao việc kế), xong lại chạy
  sentinel. Exit 3 = hết 25 phút không event: chạy lại ngay, ghi mốc restart.
  Exit 4 = đã có sentinel khác của vai này: dừng bản trùng, không xử lý event.
  Exit 5 = lỗi mạng 8 lần/backoff: báo BLOCKED_SYSTEM kèm output, cron/hook
  fallback vẫn đỡ.
- Singleton flock + state bền + seen-set: restart/replay cùng token
  không xử lý trùng; token được cấp lại sau khi về 0 hoặc sau token khác
  là assignment mới và phải wake lại. State sai kiểu/hỏng: exit 5
  fail-closed (không busy-spin, không fake event), báo BLOCKED_SYSTEM.
- Không chạy sentinel song song lúc đang code/review tích cực (không cần,
  tránh chiếm lượt); chỉ chạy ở điểm chờ. Không bỏ heartbeat/DONE schema.

## Đo bắt buộc mỗi vai

Ghi vào heartbeat/DONE kế tiếp: `sentinel_started_at`, `sentinel_returned_at`,
`exit_code`, `polls`, `event_key`, `assign_at->claim_at` hoặc
`done_at->lead_accept_at`. Timeout lượt dài chưa biết: pilot 15 phút trước,
sống đủ 2 vòng mới nâng 25 phút; lượt chết giữa sentinel = mẫu timeout, ghi
mốc cuối, hook/cron fallback đỡ, không tuyên bố 24/7.

## Token

Poll = 0 token model. Mỗi vòng sentinel trả 1 JSON ~110 byte. Chi phí thật là
model xử lý lại context khi vòng kết thúc: 25 phút/vòng = ~58 vòng/ngày/AI.
Worker context 20–60k: ~1,2–3,5 triệu token input/ngày nếu tính đủ context
mỗi vòng (cache có thể giảm, chưa đo); so với wake mỗi phút 28,8–86,4 triệu.
Lead context ~150k: ~8,6 triệu/ngày. Event thật vẫn tốn xử lý như thường.

## Rollback

Hết deadline/đạt 100% hoặc duplicate/timeout vượt ngưỡng: dừng sentinel,
trở lại hook/cron/MuseKnock/Connection như bình thường. Sentinel không tính
là bằng chứng fix wake bền; pilot 20 sạch phải ghi wake_source=sentinel riêng.


## Canonical distribution

Canonical repo path: `tools/agents/emergency_sentinel/sentinel.py`.
Verify `manifest.json` sha256/bytes before installing to
`~/.elementals-sentinel/sentinel.py`. If the repo file or manifest cannot be
read, or checksum differs, report BLOCKED_SYSTEM and do not run a substitute.
Do not copy the script from an Issue comment.
