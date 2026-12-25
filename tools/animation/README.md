# Animation curriculum gate tool

Validator cho cổng học animation/character-design/splash-art
(Issue #141, PR #227).

- Tài liệu: `docs/animation/animation-curriculum.md`
- Registry máy đọc được: `docs/animation/animation-curriculum-gate.json`
- Validator: `tools/animation/animation_curriculum_gate.py`
- Fault-injection tests: `tools/animation/test_animation_curriculum_gate.py`

Chạy validator:

```bash
python3 tools/animation/animation_curriculum_gate.py \
  --registry docs/animation/animation-curriculum-gate.json \
  --manifest assets/red_metal/pilot_pixel_idle/curriculum/gate-manifest.json \
  --doc docs/animation/animation-curriculum.md \
  --exact-head <head của PR chứa manifest>
```

Exit 0 = cổng mở (đủ read receipt từ git-main, bài tập/bài kiểm tra,
QA PASS từng chương + overall trên cùng exact-head, mọi relearning
incident đã mở khóa bằng QA PASS trên cùng exact-head). Exit 2 = cổng
khóa, lỗi in dạng JSON. Verdict exact-head lệch head kỳ vọng, hoặc
`comment_id` không phải số nguyên dương thật (kiểu bool bị từ chối),
đều khóa cổng.

Chạy tests:

```bash
python3 tools/animation/test_animation_curriculum_gate.py
```

Manifest mẫu và thứ tự cổng học nằm trong
`docs/animation/animation-curriculum.md`; registry là nguồn máy đọc
được cho version/sha256/chapters, không tự khai đã học thay QA.
