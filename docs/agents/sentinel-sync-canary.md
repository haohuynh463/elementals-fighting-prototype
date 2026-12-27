# Sentinel sync canary — anti-flap + trace (Issue #259)

Event: `gameplay-sync-canary-antiflap-trace-mainff81701-20261227-1106`
(Dev-Gameplay, ASSIGN 8111433050, base main
`ff8170175b1df743323c65f433d988ca0749ac38`). Đây là phía sync/canary
sau khi PR #275 (Sentinel anti-flap) và PR #276 (trace
schema/fixtures) đã merge: chứng minh bản canonical đang sync đúng
bytes và hành vi anti-flap/trace fail-closed giữ nguyên, trước khi
Lead quyết định wiring production cho toàn đội.

Code: `tools/agents/sentinel_sync_canary/build_canary.py`
(`verify_exact_bytes`, `run_scenarios`, `run_trace_canary`,
`run_canary`, validate `--pickup-seconds` finite/`>= 0`/cap 86400s,
CLI exit 0/2 một dòng strict JSON) +
`test_build_canary.py` (23 test). Chi tiết cách chạy và danh sách
scenario/mutation ở `tools/agents/sentinel_sync_canary/README.md`.

Fix QA FAIL exact-head `1a80c20` (verdict 8116588087, event
`gameplay-fix-pr293-numeric-manifest-seam-20261227-1612`): pickup
API strict fail-closed — huge int `±10**400` range-check trước
`float()`, bare string/container/element wrong-type và
`parse_pickup_seconds` non-string đều `MalformedPickupSeconds`,
không lỗi lạ thoát API; manifest structural validation
fail-closed — root/`files`/entry/field corrupt, `files` rỗng,
path traversal/duplicate, entry ghi đè pin đều trả
`manifest_unreadable:`/`manifest_malformed:` với `checked=[]`,
không ném, không đọc ngoài root. Regression + adversarial tests
cho đúng các ca QA và ca lân cận nằm trong 23 test trên.

Update-branch lên main `6fe023ee05e2876fb17127518b327a8767456add`
(event `gameplay-update-pr293-postmerge-20261227-1730`): canonical
emergency_sentinel đã đổi trên main mới (sentinel.py/test/README/
manifest), trace-schema không đổi; pin `manifest.json` trong
`build_canary.py` re-pin theo manifest mới (1214 bytes, sha256
`d7b91613ef626719db475cc4059b514910dba939c45dd546cc55fb5ec8e33faf`),
exact-bytes 10/10 và 23/23 test PASS trên canonical mới.

## Acceptance map

| Yêu cầu ASSIGN | Bằng chứng canary |
|---|---|
| Exact-bytes/checksum/manifest canonical | 10 file (6 manifest + manifest + 3 trace) khớp bytes/sha256; drift fail-closed |
| Replay/refire cùng role+token+seq sau CLAIM | scenario `replay_refire_after_claim`, wake đúng 1 |
| Hạ-qua-trung-gian rồi tăng trong cooldown | `dip_then_rise_in_cooldown`, wake đúng 1 |
| Token đổi/về zero | `token_change_zero_reissue`, cấp lại sau zero/token khác wake lại |
| Trace malformed từng mục fail-closed | 23/23 mutation bị reject bằng error code |
| `duplicate_wake=0`, `missed=0` | tổng cả 7 scenario đều 0 |
| Đo pickup/overhead | `detection_polls` + `overhead_ms` mỗi scenario; `--pickup-seconds` cho mẫu thật, malformed (nan/inf/-5/1e400/huge-pair/token rỗng) fail-closed exit 2 strict JSON |
| Pickup API + manifest corrupt fail-closed | huge int ±/bare string/parse non-string -> `MalformedPickupSeconds`; manifest root/entry/field corrupt/traversal/duplicate/pin-conflict -> `manifest_malformed:`/`manifest_unreadable:`, `checked=[]`, không ném |
| Residual nếu chưa production wiring | ghi rõ dưới đây và trong JSON `residual` |

Bổ sung ngoài acceptance tối thiểu: stale replay token khác, seq
reset hợp lệ hai poll, title thiếu token là no-op, rearm tường minh
bắn đúng một lần — các ca biên của chính anti-flap PR #275.

## Residual / chưa tuyên bố

- Chưa wiring canary vào sync/CI của mọi role; chưa có live trace
  sink/emitter. Canary là advisory cho tới khi Lead giao wiring.
- Pin trace-schema trong `build_canary.py` phải cập nhật cùng PR khi
  canonical trace đổi, giống manifest của emergency_sentinel.
- Không tự merge/self-verdict; QA verdict exact-head trước merge.
  `official_percent` null/NOT_PUBLISHABLE; không merge PR #200.
