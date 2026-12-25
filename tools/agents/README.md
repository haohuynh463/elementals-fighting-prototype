# Agent infrastructure validators (`tools/agents/`)

Validators for machine-readable agent-team infrastructure registries
(Issue #141). Each validator is fail-closed and ships with
fault-injection tests; documentation/registry files live under
`docs/agents/`.

## Infrastructure progress (`infra_progress.py`)

Validates `docs/agents/infra-progress-checklist.json`: fixed
denominator and weights per checklist version, binary pass values
only (`percent = 100 * sum(weight_i * pass_i) / sum(weight_i)`,
unknown/blocked/fail count as 0), evidence required for every pass,
no subjective partial credit, no game/content scope items, and
`official_percent` must stay null until an independent QA verdict
passes the exact head.

```bash
python3 tools/agents/infra_progress.py docs/agents/infra-progress-checklist.json
python3 -m unittest tools/agents/test_infra_progress.py
```

See `docs/agents/infra-progress.md` for the checklist, arithmetic,
blockers and verification gate. This section is identical to the
PR #228 version of this file; whichever PR merges second rebases
this README instead of dropping either section.

## Learning gate (`learning_gate.py`)

Validator fail-closed cho learning-gate toàn đội (Issue #141, gồm
Lead, không ngoại lệ). Chi tiết: `docs/agents/learning-gate.md`;
registry: `docs/agents/learning-gate.json`; quy tắc canonical ngắn:
`AGENTS.md` mục "Learning gate".

```text
python3 tools/agents/learning_gate.py
python3 -m unittest discover -s tools/agents -p 'test_*.py' -v
```

Exit 0 chỉ khi mọi vai (kể cả Lead) mở khóa bằng verdict PASS độc
lập và cổng game nhất quán với cổng hạ tầng. Validator đối chiếu
file thật + sha256 dưới `--root` (mặc định thư mục hiện tại), bắt
buộc `tested_exact_head` khớp verdict, incident mở khóa cần học
lại + retest cấu trúc, metadata/`status`/`enforcement` giữ
`advisory`, context mode ràng đúng event hiện tại. Registry khởi
tạo đang khóa cả 6 vai nên validator exit 1 kèm đúng 6 violation
`gate_locked` — đúng trạng thái cổng đang đóng, advisory cho tới
QA PASS exact-head + merge `main` có SHA + sync/checksum bản
deploy (nếu có).
