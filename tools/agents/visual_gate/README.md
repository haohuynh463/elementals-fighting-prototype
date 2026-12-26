# Visual-gate validator

Validator hồ sơ design sheet 5 nhân vật (Rion/Kael/Selene/Raka/Doro)
cho QA visual gate — Issue #141,
event `content-visual-gate-validator-20261226-0900`,
owner Character/Content.

```bash
python3 tools/agents/visual_gate/visual_gate_validator.py \
  tools/agents/visual_gate/fixtures/valid_5chars.json
python3 tools/agents/visual_gate/test_visual_gate_validator.py
```

Exit 0 khi hồ sơ đủ schema strict (canvas 256x256, pivot (128,240),
baseline y=240, 6 góc, tay nắm/mở/cầm vũ khí, chân bám đất, palette
hex, số đo identity-lock lệch ≤2px, checklist đếm tay/chân/khớp,
`identity_lock_ref` đúng canonical anchor của chính nhân vật);
exit 2 kèm JSON lý do khi thiếu/sai/trùng bất kỳ mục nào, kể cả
khóa JSON trùng ở bất kỳ cấp nào (top-level/nested). QA chạy
validator trước khi xem preview; validator không thay QA visual gate
của con người và không tuyên bố art đạt.

Schema đầy đủ, enforcement point, owner/expiry và giới hạn còn lại:
`docs/animation/visual-gate-validator.md`.
