# Deployed sync exact-bytes + checksum/dry-run (Issue #141)

docs_sync: updated

Event: `presentation-deployed-sync-checksum-20261226-0725`
(work_key `presentation:p1:deployed-sync-checksum-dry-run:v1`, nhóm B:
GitHub signal/hook/cron như cũ, không Muse Connection).
Manifest máy đọc được: `docs/agents/deployed-sync-manifest.json`
(schema `deployed-sync-manifest/v1`, 18 entries). Dry-run:
`tools/agent_bell/bootstrap_sync.py --dry-run`.

## Vì sao cần manifest này

Lead kiểm chứng 07:25+07 26/12/2026: `main` đã tiến tới `752928cd`
(merge PR #235 semantic duplicate guard cho `lead_automation.py`,
trước đó PR #234 approval-card bootstrap guard, PR #233 curriculum),
nhưng chưa có bằng chứng deployed watchdog/helper/coordinator/
lead_automation exact-bytes từ `main` mới cho từng vai + Lead.
Kiểm chứng local của Dev-Presentation xác nhận lệch thật:
`tools/agent_bell/CANONICAL_MANIFEST.json` trên `752928cd` còn ghi
sha256 cũ của `bootstrap_sync.py` (`abac3f3eed94...`) và
`test_bootstrap_sync.py` (`e604c98f2392...`) trong khi bytes canonical
sau PR #234 đã khác — sync theo manifest cũ sẽ fail-closed
`hash_mismatch` ở mọi vai. PR này refresh manifest canonical lên
version `1.4.5` với sha256 của bytes trong chính PR (sau merge,
`main` khớp manifest), đồng thời lập manifest exact-bytes toàn đội
ở dưới. Guard semantic PR #235 chỉ có hiệu lực khi bản deployed
Lead sync đúng checksum `lead_automation.py` trong bảng. Bằng chứng
sau ASSIGN: Lead báo 8080356109 đã sync deployed Lead
`lead_automation.py` exact-bytes sha256
`af413cbb4f7abfaa997428b96810e6d2de9de163559fb6f806871f9b3442e5c2`
(68010 B, khớp entry manifest này) kèm fault-injection
`duplicate_existing` zero-write; residual legacy expectation chưa có
`semantic_key` và QA verify deployed vẫn còn, incident chưa đóng.

Lưu ý base: mọi entry trừ `bootstrap_sync.py`/`test_bootstrap_sync.py`
hash đúng bytes `main` `752928cd6e239acf6878cff06bc1e93666429ebd`;
hai entry đó hash bytes của PR này (dry-run + test mới), tức bytes
`main` sau khi Lead merge. QA verify checksum trên exact-head của PR.

## Manifest exact-bytes (A1)

| group | repo_path | bytes | sha256 | roles | deployed_path | sync_method |
| --- | --- | ---: | --- | --- | --- | --- |
| helper | `tools/agent_bell/agent_bell.py` | 62090 | `ba37f5bd7b79d7138945b593843b6f39d33551aad1eaeea62094c4f2822fe368` | gameplay,presentation,platform,qa,content,lead | `<role deployed helper dir>/agent_bell.py` | bootstrap_sync |
| helper | `tools/agent_bell/test_agent_bell.py` | 46347 | `061fba1aacdc8a518f7e15807ef0602710d9a99f7db02e720256f0845ab1ad6d` | gameplay,presentation,platform,qa,content,lead | `<role deployed helper dir>/test_agent_bell.py` | bootstrap_sync |
| helper | `tools/agent_bell/README.md` | 17052 | `255f6d4a833e6023a0d78aefff65610484214b5f8452669a0f92364488e64293` | gameplay,presentation,platform,qa,content,lead | `<role deployed helper dir>/README.md` | bootstrap_sync |
| helper | `tools/agent_bell/bootstrap_sync.py` | 24515 | `7f19826c595aed9cabe17d0bd7d86327f2a0e128aa9e8df4596f3367245c4562` | gameplay,presentation,platform,qa,content,lead | `<role deployed helper dir>/bootstrap_sync.py` | bootstrap_sync |
| helper | `tools/agent_bell/test_bootstrap_sync.py` | 16298 | `cffa4f0695c5f20ca93363d642347099bede30f1d900fb0aacd29a0a4dcdf1cf` | gameplay,presentation,platform,qa,content,lead | `<role deployed helper dir>/test_bootstrap_sync.py` | bootstrap_sync |
| helper | `tools/lead_automation/agent_helper.py` | 21765 | `5ae439fa1d0937d8d3ecf9ca314576cf2b82afc6cce68f1ed8ee7b3d69a62acd` | gameplay,presentation,platform,qa,content,lead | `<role deployed helper dir>/agent_helper.py` | manual_checksum_copy |
| watchdog | `tools/lead_automation/watchdog.py` | 107300 | `ef21c1c7a9055086dca18cf6619bfb2ac8057e65f4268ffa7d64fa863406642e` | lead | `<role deployed helper dir>/watchdog.py` | bootstrap_sync_lead_only |
| watchdog | `tools/agent_watchdog/watchdog.py` | 38225 | `931326e6977cc0145fb12a682492fd43bf4d8c3bb00aab27c06525a4aba33cc3` | lead | `<role deployed helper dir>/agent_watchdog/watchdog.py` | manual_checksum_copy |
| watchdog | `tools/agent_watchdog/__init__.py` | 1 | `01ba4719c80b6fe911b091a7c05124b64eeece964e09c058ef8f9805daca546b` | lead | `<role deployed helper dir>/agent_watchdog/__init__.py` | manual_checksum_copy |
| coordinator | `tools/coordinator_shadow/coordinator.mjs` | 29555 | `3358072c653a38c9caeb1f852cdba61b838c15a492b7e3f0eafe7375be1e1a70` | lead,platform | `<role deployed helper dir>/coordinator_shadow/coordinator.mjs` | shadow_only_no_deploy |
| coordinator | `tools/coordinator_shadow/test_coordinator.mjs` | 19777 | `6be4313d90f90930819d3a57ef7be3465d9aab5b30358fa3970f65a279b1bfcc` | lead,platform | `<role deployed helper dir>/coordinator_shadow/test_coordinator.mjs` | shadow_only_no_deploy |
| coordinator | `tools/lead_automation/coordinator_takeover.py` | 24062 | `ae41e03058f7588ea156b5f97bd88a9e301ee249010a6c41385aa75d2314deb2` | lead | `<role deployed helper dir>/coordinator_takeover.py` | manual_checksum_copy |
| lead_automation | `tools/lead_automation/lead_automation.py` | 68010 | `af413cbb4f7abfaa997428b96810e6d2de9de163559fb6f806871f9b3442e5c2` | lead | `<role deployed helper dir>/lead_automation.py` | manual_checksum_copy |
| lead_automation | `tools/lead_automation/execution_lease.py` | 25294 | `d24c556d01cd82c52048fa2b3a0b2ed01e89f465e942b6d86cb25149a2c60bfb` | lead | `<role deployed helper dir>/execution_lease.py` | manual_checksum_copy |
| lead_automation | `tools/lead_automation/wiring.py` | 36209 | `a7923932fe5f3b617a6443973ccca0adef8c72082acd0f62bb2944f66798889b` | lead | `<role deployed helper dir>/wiring.py` | manual_checksum_copy |
| lead_automation | `tools/lead_automation/report_validator.py` | 15412 | `ad54536af780cbbb207ba41dbc1f207ad8c7df2024224a440516d159eea4eab9` | lead | `<role deployed helper dir>/report_validator.py` | manual_checksum_copy |
| observability | `tools/agent_observability/trace_gate.py` | 11456 | `f5eebebcaf112ccdc68d165320fbd2d55193d0031a1c48872d618d08af801d56` | lead,platform | `<role deployed helper dir>/agent_observability/trace_gate.py` | manual_checksum_copy |
| observability | `tools/agent_observability/lifecycle.py` | 11129 | `045f66d01fa715bc466953586b94e4140fa08f2a5569761167caaef9146b7420` | lead,platform | `<role deployed helper dir>/agent_observability/lifecycle.py` | manual_checksum_copy |

Đường deployed đã đo được: Dev-Presentation
`~/workspace/tools/agent_bell/` (5 file helper). Đường deployed của
gameplay/platform/qa/content/Lead không truy cập được từ tài khoản
Dev-Presentation (`unknown_from_presentation_account` trong manifest
JSON) — mỗi vai tự báo đường dẫn + checksum của mình, không ai tuyên
bố hộ vai khác. Coordinator vẫn shadow-only
(`shadow_only_no_deploy`): manifest ghi bytes canonical để đối chiếu,
không deploy/cutover trong event này.

## Dry-run từng vai (A2)

```bash
python3 tools/agent_bell/bootstrap_sync.py --dry-run \
  --manifest-file docs/agents/deployed-sync-manifest.json \
  --canonical-root <checkout-main> \
  --deployed-dir presentation=~/workspace/tools/agent_bell \
  --deployed-dir lead=<thư-mục-deployed-của-lead>
# lặp --deployed-dir cho gameplay/platform/qa/content
```

Dry-run chỉ đọc: `writes: 0`, `network_requests: 0`, `card_count: 0`,
không lock/state/audit, không ghi đè khi lệch. Exit 0 chỉ khi mọi
thư mục deployed được cấp khớp mọi entry của vai đó (`verified`);
lệch/thiếu/không truy cập được exit 2 kèm report từng file
(`match`/`drift`/`missing`/`not_accessible`).

Kết quả đo thật 26/12/2026 (Dev-Presentation, trước sync thật):
`result: drift`, 18 canonical files, `bytes_checked: 574497`,
`latency_ms: 1.890`, requests 0, writes 0, cards 0.

- presentation: `agent_bell.py`/`test_agent_bell.py` match;
  `README.md` drift (PR này thêm mục dry-run), `bootstrap_sync.py`
  drift (deployed `abac3f3eed94...` = manifest cũ 1.4.4),
  `test_bootstrap_sync.py` drift (deployed `e604c98f2392...`),
  `agent_helper.py` missing trong thư mục helper deployed (chưa có
  bản deployed ở đường dẫn đã đo).
- gameplay/platform/qa/content/lead: `not_accessible` từ tài khoản
  Dev-Presentation — chưa kết luận khớp/lệch, chờ từng vai tự chạy
  dry-run và báo checksum (checklist một đợt ở dưới).

## Fault-injection fail-closed (A3)

`tools/agent_bell/test_bootstrap_sync.py` lớp `DryRunTest` (7 test,
tổng suite 22/22):

- deployed lệch 1 byte -> `drift`, bytes deployed giữ nguyên, không
  lock/state/audit nào được tạo;
- deployed thiếu file -> `missing`, exit 2, không ghi;
- manifest checksum sai/cũ so với canonical bytes ->
  `manifest_checksum_mismatch` chặn trước mọi verdict từng vai,
  không sync một phần;
- canonical thiếu file -> `canonical_missing` fail-closed;
- thư mục vai không truy cập được -> `not_accessible`, không bao giờ
  `verified`;
- `CANONICAL_MANIFEST.json` lệch bytes repo (manifest cũ kiểu
  PR #234) -> test `test_canonical_manifest_hashes_match_repo_bytes`
  fail ngay trong suite, không chờ tới lúc sync trên máy từng vai.

## Đường sync thật an toàn (sau QA PASS exact-head + Lead merge)

Chưa tuyên bố deployed toàn đội trong event này. Sync thật là một
đợt duy nhất do Lead giao sau QA verdict PASS exact-head + merge:

1. Lead báo trước trên Issue #141 một event sync mới (mở batch thẻ:
   tối đa 1 thẻ/vai, `--force --new-batch` cho helper; cần thẻ thứ
   hai thì BLOCKED, không tự sinh thẻ ngoài kế hoạch).
2. Mỗi vai (gameplay/presentation/platform/qa/content) chạy
   `bootstrap_sync.py --role <vai> --local-dir <deployed>` một lần,
   báo `verified`/`synced` + sha256 từng file; Lead thêm watchdog
   mặc định và copy tay các file `manual_checksum_copy`
   (`lead_automation.py` kèm fixture duplicate dry-run theo
   `tools/lead_automation/README.md`, `execution_lease.py`,
   `wiring.py`, `report_validator.py`, `agent_helper.py`,
   `coordinator_takeover.py`, `agent_watchdog/`,
   `agent_observability/`) rồi đối chiếu sha256 với manifest này.
3. Vai nào lệch nguồn chưa rõ thì dừng, báo drift + checksum hai
   phía, không ghi đè; QA verify checksum độc lập trước khi Lead
   tuyên bố guard PR #234/#235 có hiệu lực deployed.
4. Không deploy signal thử, không bắn chuông thử, không vượt
   breaker gate trong đợt sync; process/pilot/breaker vẫn mở.

## Overhead (A4)

Dry-run đo được: latency 1.890 ms cho 18 file/574497 bytes canonical
+ 6 vai, 0 network request, 0 write, 0 card, token_proxy 0 (script
local thuần). Chi phí thật của đợt sync sau này là tối đa 1 thẻ/vai
theo batch đã báo trước; ngoài batch đó `card_count_routine: 0`.
