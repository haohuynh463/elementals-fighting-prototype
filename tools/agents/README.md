# tools/agents

- `learning_gate.py` — validator fail-closed cho learning-gate toàn
  đội (Issue #141). Chi tiết: `docs/agents/learning-gate.md`;
  registry: `docs/agents/learning-gate.json`; quy tắc canonical ngắn:
  `AGENTS.md` mục "Learning gate".
- `test_learning_gate.py` — fault-injection tests.

```text
python3 tools/agents/learning_gate.py
python3 -m unittest discover -s tools/agents -p 'test_*.py' -v
```

Exit 0 chỉ khi mọi vai (kể cả Lead) mở khóa bằng verdict PASS độc
lập và cổng game nhất quán với cổng hạ tầng. Registry khởi tạo đang
khóa cả 6 vai nên validator exit 1 kèm danh sách violation — đúng
trạng thái cổng đang đóng, advisory cho tới QA PASS exact-head +
merge `main` có SHA + sync/checksum bản deploy (nếu có).
