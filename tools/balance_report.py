#!/usr/bin/env python3
"""Báo cáo cân bằng từ hằng số CHARACTER_STATS trong scripts/main.gd.

Mỗi nhân vật có bảng `attacks` và `anim_durations` riêng; báo cáo in một
bảng Markdown cho từng nhân vật.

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
CHARACTER_NAMES = {
    "fire_knight": "Fire Knight",
    "wind_hashashin": "Wind Hashashin",
}
NUMBER_RE = r"-?\d+(?:\.\d+)?"


def extract_braced_block(source: str, start: int, label: str) -> str:
    """Trả về phần thân của khối {...} bắt đầu tại `start` (đếm ngoặc)."""
    depth = 0
    for index in range(start, len(source)):
        char = source[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return source[start + 1 : index]
    raise ValueError(f"{label} thiếu dấu đóng ngoặc '}}'")


def extract_const_block(source: str, name: str) -> str:
    """Trả về phần thân {...} của `const <name> := { ... }` (đếm ngoặc)."""
    match = re.search(rf"const\s+{re.escape(name)}\s*:=\s*\{{", source)
    if not match:
        raise ValueError(f"Không tìm thấy hằng số {name} trong file nguồn")
    return extract_braced_block(source, match.end() - 1, f"Hằng số {name}")


def extract_key_block(block: str, key: str, label: str) -> str:
    """Trả về phần thân {...} của mục `"<key>": { ... }` trong `block`."""
    match = re.search(rf'"{re.escape(key)}"\s*:\s*\{{', block)
    if not match:
        raise ValueError(f"{label} thiếu mục '{key}'")
    return extract_braced_block(block, match.end() - 1, f"{label} mục '{key}'")


def parse_anim_durations(block: str) -> dict[str, float]:
    durations: dict[str, float] = {}
    for key, value in re.findall(rf'"([A-Za-z0-9_]+)"\s*:\s*({NUMBER_RE})', block):
        durations[key] = float(value)
    if not durations:
        raise ValueError("Bảng anim_durations không có mục nào đọc được")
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
        raise ValueError("Bảng attacks không có mục nào đọc được")
    return attacks


def parse_character_stats(block: str) -> dict[str, dict]:
    """Đọc bảng attacks/anim_durations riêng của từng nhân vật.

    Một mục cấp nhân vật là mục chứa cả hai bảng con `attacks` và
    `anim_durations`; các mục lồng bên trong không thỏa điều kiện này.
    """
    characters: dict[str, dict] = {}
    for match in re.finditer(r'"([A-Za-z0-9_]+)"\s*:\s*\{', block):
        char_id = match.group(1)
        if char_id in characters:
            continue
        body = extract_braced_block(
            block, match.end() - 1, f"Nhân vật '{char_id}'"
        )
        if '"attacks"' not in body or '"anim_durations"' not in body:
            continue
        label = f"Nhân vật '{char_id}'"
        characters[char_id] = {
            "attacks": parse_attacks(extract_key_block(body, "attacks", label)),
            "anim_durations": parse_anim_durations(
                extract_key_block(body, "anim_durations", label)
            ),
        }
    missing = [char_id for char_id in CHARACTER_NAMES if char_id not in characters]
    if missing:
        raise ValueError(
            "CHARACTER_STATS thiếu nhân vật: " + ", ".join(missing)
        )
    # Giữ thứ tự khai báo chuẩn để output ổn định giữa các lần chạy.
    ordered = {char_id: characters[char_id] for char_id in CHARACTER_NAMES}
    ordered.update(
        (char_id, stats)
        for char_id, stats in characters.items()
        if char_id not in ordered
    )
    return ordered


def fmt(value: float, decimals: int = 2) -> str:
    """In số gọn: bỏ phần thập phân thừa (7.0 -> '7', 0.55 -> '0.55')."""
    text = f"{value:.{decimals}f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def build_character_table(char_id: str, stats: dict) -> list[str]:
    attacks = stats["attacks"]
    durations = stats["anim_durations"]
    display_name = CHARACTER_NAMES.get(char_id, char_id)
    lines = [
        f"### {display_name} (`{char_id}`)",
        "",
        "| Đòn | Sát thương | Tầm (px) | Năng lượng (`energy`) | "
        "Thời điểm chạm | Thời lượng (s) | DPS lý thuyết |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name, spec in attacks.items():
        if name not in durations:
            raise ValueError(
                f"Đòn '{name}' của '{char_id}' không có thời lượng "
                "trong anim_durations"
            )
        duration = durations[name]
        if duration <= 0:
            raise ValueError(
                f"Thời lượng của '{name}' ({char_id}) phải > 0, "
                f"nhận được {duration}"
            )
        if not 0.0 <= spec["hit_at"] <= 1.0:
            raise ValueError(
                f"hit_at của '{name}' ({char_id}) phải nằm trong [0, 1], "
                f"nhận được {spec['hit_at']}"
            )
        hit_time = spec["hit_at"] * duration
        dps = spec["damage"] / duration
        lines.append(
            f"| `{name}` | {fmt(spec['damage'])} | {fmt(spec['range'])} | "
            f"{fmt(spec['energy'])} | {hit_time:.3f}s ({fmt(spec['hit_at'])} × thời lượng) | "
            f"{fmt(duration)} | {dps:.2f} |"
        )
    return lines


def build_report(characters: dict[str, dict]) -> str:
    lines: list[str] = []
    for char_id, stats in characters.items():
        if lines:
            lines.append("")
        lines += build_character_table(char_id, stats)
    stats_values = list(characters.values())
    identical = all(stats == stats_values[0] for stats in stats_values[1:])
    if identical:
        comparison_note = (
            "- Nhận xét: Fire Knight và Wind Hashashin đã có bảng `attacks` và "
            "`anim_durations` riêng trong `CHARACTER_STATS`, nhưng giá trị baseline "
            "hiện tại của hai nhân vật vẫn giống hệt nhau. Khác biệt cân bằng giữa "
            "hai nhân vật chưa nằm ở các thông số này."
        )
    else:
        comparison_note = (
            "- Nhận xét: Fire Knight và Wind Hashashin có bảng `attacks` và "
            "`anim_durations` riêng trong `CHARACTER_STATS` và giá trị hiện tại "
            "đã khác nhau; đối chiếu từng dòng của hai bảng để thấy chênh lệch."
        )
    lines += [
        "",
        "- DPS lý thuyết = sát thương / thời lượng animation, giả định đòn nào cũng trúng "
        "và lặp lại ngay khi hết animation; chưa tính trượt, đỡ đòn, hồi chiêu hay khoảng nghỉ giữa các đòn.",
        "- Cột năng lượng là giá trị thô của trường `energy` trong bảng `attacks` của từng "
        "nhân vật; báo cáo này chưa tính chi phí kích hoạt, tốc độ hồi năng lượng hay năng lượng nhận khi bị đánh.",
        comparison_note,
    ]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="In bảng cân bằng Markdown theo nhân vật từ CHARACTER_STATS trong main.gd"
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
        characters = parse_character_stats(
            extract_const_block(source, "CHARACTER_STATS")
        )
        sys.stdout.write(build_report(characters))
    except (OSError, ValueError) as error:
        print(f"Lỗi: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
