#!/usr/bin/env python3
"""Báo cáo cân bằng từ hằng số ATTACKS / ANIM_DURATIONS trong scripts/main.gd.

Chỉ dùng thư viện chuẩn. Parse an toàn bằng regex + đếm ngoặc nhọn,
không eval/exec nội dung file GDScript.

Cách chạy (từ gốc repo):
    python3 tools/balance_report.py
    python3 tools/balance_report.py --source scripts/main.gd
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

REQUIRED_FIELDS = ("damage", "range", "energy", "hit_at")
NUMBER_RE = r"-?\d+(?:\.\d+)?"


def extract_const_block(source: str, name: str) -> str:
    """Trả về phần thân {...} của `const <name> := { ... }` (đếm ngoặc)."""
    match = re.search(rf"const\s+{re.escape(name)}\s*:=\s*\{{", source)
    if not match:
        raise ValueError(f"Không tìm thấy hằng số {name} trong file nguồn")
    start = match.end() - 1  # vị trí dấu '{' mở
    depth = 0
    for index in range(start, len(source)):
        char = source[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return source[start + 1 : index]
    raise ValueError(f"Hằng số {name} thiếu dấu đóng ngoặc '}}'")


def parse_anim_durations(block: str) -> dict[str, float]:
    durations: dict[str, float] = {}
    for key, value in re.findall(rf'"([A-Za-z0-9_]+)"\s*:\s*({NUMBER_RE})', block):
        durations[key] = float(value)
    if not durations:
        raise ValueError("ANIM_DURATIONS không có mục nào đọc được")
    return durations


def parse_attacks(block: str) -> dict[str, dict[str, float]]:
    attacks: dict[str, dict[str, float]] = {}
    entry_re = re.compile(r'"([A-Za-z0-9_]+)"\s*:\s*\{([^{}]*)\}')
    field_re = re.compile(rf'"([A-Za-z0-9_]+)"\s*:\s*({NUMBER_RE})')
    for name, body in entry_re.findall(block):
        spec = {key: float(value) for key, value in field_re.findall(body)}
        missing = [field for field in REQUIRED_FIELDS if field not in spec]
        if missing:
            raise ValueError(f"Đòn '{name}' thiếu trường: {', '.join(missing)}")
        attacks[name] = spec
    if not attacks:
        raise ValueError("ATTACKS không có mục nào đọc được")
    return attacks


def fmt(value: float, decimals: int = 2) -> str:
    """In số gọn: bỏ phần thập phân thừa (7.0 -> '7', 0.55 -> '0.55')."""
    text = f"{value:.{decimals}f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def build_report(attacks: dict[str, dict[str, float]],
                 durations: dict[str, float]) -> str:
    lines = [
        "| Đòn | Sát thương | Tầm (px) | Năng lượng (`energy`) | "
        "Thời điểm chạm | Thời lượng (s) | DPS lý thuyết |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name, spec in attacks.items():
        if name not in durations:
            raise ValueError(f"Đòn '{name}' không có thời lượng trong ANIM_DURATIONS")
        duration = durations[name]
        if duration <= 0:
            raise ValueError(f"Thời lượng của '{name}' phải > 0, nhận được {duration}")
        if not 0.0 <= spec["hit_at"] <= 1.0:
            raise ValueError(
                f"hit_at của '{name}' phải nằm trong [0, 1], nhận được {spec['hit_at']}"
            )
        hit_time = spec["hit_at"] * duration
        dps = spec["damage"] / duration
        lines.append(
            f"| `{name}` | {fmt(spec['damage'])} | {fmt(spec['range'])} | "
            f"{fmt(spec['energy'])} | {hit_time:.3f}s ({fmt(spec['hit_at'])} × thời lượng) | "
            f"{fmt(duration)} | {dps:.2f} |"
        )
    lines += [
        "",
        "- DPS lý thuyết = sát thương / thời lượng animation, giả định đòn nào cũng trúng "
        "và lặp lại ngay khi hết animation; chưa tính trượt, đỡ đòn, hồi chiêu hay khoảng nghỉ giữa các đòn.",
        "- Cột năng lượng là giá trị thô của trường `energy` trong `ATTACKS`; báo cáo này chưa tính "
        "chi phí kích hoạt, tốc độ hồi năng lượng hay năng lượng nhận khi bị đánh.",
        "- Nhận xét: hiện chỉ có một bảng `ATTACKS` và một bảng `ANIM_DURATIONS` dùng chung, "
        "không có bảng thông số riêng theo nhân vật trong hai hằng số này. Nghĩa là Fire Knight và "
        "Wind Hashashin đang dùng chung sát thương, tầm, năng lượng, thời điểm chạm và thời lượng "
        "cho từng đòn; khác biệt cân bằng giữa hai nhân vật (nếu có) chưa nằm ở các thông số này.",
    ]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="In bảng cân bằng Markdown từ ATTACKS/ANIM_DURATIONS trong main.gd"
    )
    default_source = Path(__file__).resolve().parents[1] / "scripts" / "main.gd"
    parser.add_argument(
        "--source",
        type=Path,
        default=default_source,
        help=f"Đường dẫn main.gd (mặc định: {default_source})",
    )
    args = parser.parse_args(argv)
    try:
        source = args.source.read_text(encoding="utf-8")
        attacks = parse_attacks(extract_const_block(source, "ATTACKS"))
        durations = parse_anim_durations(extract_const_block(source, "ANIM_DURATIONS"))
        sys.stdout.write(build_report(attacks, durations))
    except (OSError, ValueError) as error:
        print(f"Lỗi: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
