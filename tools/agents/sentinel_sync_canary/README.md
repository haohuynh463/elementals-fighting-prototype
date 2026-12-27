# Sentinel sync canary (Issue #259)

Dev-Gameplay sync/canary phía sau PR #275 (Sentinel anti-flap) và
PR #276 (trace schema/fixtures), dựng từ main
`ff8170175b1df743323c65f433d988ca0749ac38`, event
`gameplay-sync-canary-antiflap-trace-mainff81701-20261227-1106`.

## Chạy

```bash
python3 tools/agents/sentinel_sync_canary/build_canary.py \
  --pickup-seconds 538
python3 tools/agents/sentinel_sync_canary/test_build_canary.py
```

CLI in đúng một dòng JSON, exit `0` khi pass, `2` khi fail (kể cả
canary tự lỗi — fail-closed, không traceback ra stdout).

## Canary kiểm gì

1. **Exact bytes/checksum/manifest**: 6 file trong
   `tools/agents/emergency_sentinel/manifest.json` khớp `bytes` +
   `sha256`, cộng pin riêng cho `manifest.json` và 3 file trace
   schema (`tools/lead_automation/sentinel_trace_schema.py`, test của
   nó, `docs/agents/sentinel-trace-schema.md`) vì manifest không phủ
   chúng. Canonical đổi mà không cập nhật manifest/pin cùng PR thì
   canary fail `drift:<path>` — đó là tín hiệu sync có chủ đích.
   Manifest corrupt cấu trúc (root/`files`/entry sai kiểu, `files`
   rỗng, entry thiếu/thừa trường, `bytes` bool/float/âm/huge-int,
   `sha256` sai format, path tuyệt đối/traversal/duplicate, entry
   ghi đè pin trace/manifest) fail-closed bằng
   `manifest_malformed:...`/`manifest_unreadable:...` trong
   `errors`, `checked=[]`, không ném exception và không đọc ngoài
   root; `run_canary`/CLI vẫn exit `2` một dòng strict JSON.
2. **Anti-flap trên canonical `sentinel.run` thật** (feed Atom giả,
   mỗi poll là một lượt supervisor re-arm, state bền qua các lượt):
   replay/refire cùng role+token+seq sau CLAIM; hạ-qua-trung-gian
   rồi tăng lại trong cooldown; token đổi/về `0`/cấp lại; stale
   replay token khác; seq reset hợp lệ (token mới bền 2 poll);
   title thiếu token của role là no-op; rearm tường minh bắn đúng
   một lần. Mỗi scenario khai `expected_wakes`;
   `duplicate_wake_total` và `missed_total` phải bằng `0`.
3. **Trace schema fail-closed**: chain START/EXIT hợp lệ qua
   `validate_chain` + strict `fallback_reduction_gate`; 23 mutation
   malformed (mỗi mục schema một ca: missing/extra/forbidden field,
   schema/role/hash/timestamp/interval sai, bool thay int, gap
   không giải thích, event exit thiếu `event_id`/sai `wake_source`,
   `error_code` sai chỗ, token/seq sai, `poll_count` không khả thi,
   trùng record, seq regression, START quá hạn không EXIT, record
   không phải object, chain rỗng) đều bị reject bằng error code,
   không ném exception.
4. **Pickup/overhead**: mỗi scenario ghi `polls`, `detection_polls`,
   `overhead_ms` đo thật; poll interval canonical 20s chặn trên
   pickup mô phỏng. `--pickup-seconds` nhận mẫu pickup thật đo được
   (vd CLAIM này 538s) và tóm tắt n/median/p95/max. Mẫu phải finite,
   `>= 0` và `<= 86400` giây (cap 24 giờ; median tính overflow-safe):
   `nan`/`inf`/`-inf`/`1e400`/`-5`/huge-pair `1e308,1e308`/token rỗng
   hay text malformed đều fail-closed — exit `2`, `ok=false`, đúng một
   dòng strict JSON (không token `NaN`/`Infinity`). Tầng API cùng
   contract: `validate_pickup_seconds`/`summarise_pickup_seconds`
   chỉ nhận list/tuple mẫu số thật (bool không phải số) hoặc chuỗi
   thập phân, range-check int trước `float()` nên huge int
   `±10**400`, bare string, bytes/dict/set/generator và phần tử
   wrong-type đều ném `MalformedPickupSeconds` (không
   `OverflowError`/`AttributeError`/`TypeError` lạ thoát API, không
   iterate ký tự của bare string); `parse_pickup_seconds` reject
   non-string bằng cùng lỗi. Biên hợp lệ `0`/`86400` giữ nguyên,
   median overflow-safe. Test: 23 test trong
   `test_build_canary.py`.

## Residual

Canary này **chưa** phải production wiring: chưa gắn vào đường sync
của mọi role, chưa có live trace sink/emitter, và không tự tuyên bố
machine enforcement. Lead/Dev-Platform quyết định wiring vào CI/sync
và rollout; tới lúc đó đây là bằng chứng chạy được, không phải cổng
đã đóng. `official_percent` vẫn null/NOT_PUBLISHABLE; không merge
PR #200 bằng việc này.
