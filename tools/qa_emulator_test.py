#!/usr/bin/env python3
"""QA emulator gameplay test for Elementals/Rion (PR #340).

Drives the real exported APK on the Android emulator with adb taps on the
touch controls, and verifies behaviour from the game's own logcat markers
([QA_EVENT]/[QA_HIT]/[QA_SFX]/[QA_SNAPSHOT] printed by scripts/main.gd).
Records screen video + screenshots as evidence. Exits non-zero if any
case FAILs; every case is reported PASS/FAIL in build/qa-results.txt.

Design viewport is 1280x720 (stretch canvas_items/keep); taps are mapped
from design coordinates to the actual device resolution.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from pathlib import Path

PKG = "com.hao.elementalsfighting"
BUILD = Path("build")
SHOTS = BUILD / "qa-shots"
RESULTS: list[tuple[str, bool, str]] = []

# Touch-control centres in design coordinates (scripts/presentation/hud_touch.gd)
BTN = {
    "left": (72, 564), "right": (180, 564), "jump": (288, 564),
    "defend": (72, 640), "roll": (180, 640), "select": (640, 640),
    "restart": (900, 640), "special": (1148, 480),
    "skill1": (900, 564), "skill2": (1016, 564), "attack": (1156, 564),
}
CARD_X = [199, 493, 787, 1081]  # fire, wind, monk, rion
CARD_Y = 360


def sh(*args: str, timeout: int = 60) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout)


def adb(*args: str, timeout: int = 60) -> str:
    return sh("adb", *args, timeout=timeout).stdout


def record(case: str, ok: bool, detail: str = "") -> bool:
    RESULTS.append((case, ok, detail))
    print(f"[QA_CASE] {'PASS' if ok else 'FAIL'} {case} {detail}", flush=True)
    return ok


class Device:
    def __init__(self) -> None:
        out = adb("shell", "wm", "size")
        m = re.search(r"(\d+)x(\d+)", out)
        self.w, self.h = (int(m.group(1)), int(m.group(2))) if m else (1280, 720)
        if self.w < self.h:  # landscape game; wm size may report portrait
            self.w, self.h = self.h, self.w
        self.scale = min(self.w / 1280.0, self.h / 720.0)
        self.ox = (self.w - 1280 * self.scale) / 2
        self.oy = (self.h - 720 * self.scale) / 2
        print(f"[QA] device {self.w}x{self.h} scale={self.scale:.3f} "
              f"offset=({self.ox:.0f},{self.oy:.0f})", flush=True)

    def xy(self, dx: float, dy: float) -> tuple[int, int]:
        return int(self.ox + dx * self.scale), int(self.oy + dy * self.scale)

    def tap(self, dx: float, dy: float) -> None:
        x, y = self.xy(dx, dy)
        adb("shell", "input", "tap", str(x), str(y))

    def tap_btn(self, name: str) -> None:
        self.tap(*BTN[name])

    def hold_btn(self, name: str, ms: int) -> None:
        x, y = self.xy(*BTN[name])
        adb("shell", "input", "swipe", str(x), str(y), str(x), str(y), str(ms),
            timeout=ms // 1000 + 30)

    def shot(self, name: str) -> None:
        SHOTS.mkdir(parents=True, exist_ok=True)
        data = subprocess.run(["adb", "exec-out", "screencap", "-p"],
                              capture_output=True, timeout=60).stdout
        (SHOTS / f"{name}.png").write_bytes(data)
        print(f"[QA] screenshot {name}.png {len(data)} bytes", flush=True)


def logcat() -> str:
    return adb("logcat", "-d", timeout=120)


def count(pattern: str, text: str | None = None) -> int:
    return len(re.findall(pattern, text if text is not None else logcat()))


def wait_count(pattern: str, baseline: int, timeout: float = 15.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if count(pattern) > baseline:
            return True
        time.sleep(0.4)
    return False


def player_states(text: str) -> list[str]:
    return re.findall(r"\[QA_EVENT\] state side=player id=\w+ state=(\w+)", text)


def has_subsequence(seq: list[str], wanted: list[str]) -> bool:
    it = iter(seq)
    return all(any(item == w for item in it) for w in wanted)


def snapshot_overloads(text: str) -> list[int]:
    return [int(v) for v in re.findall(
        r"\[QA_SNAPSHOT\].*?player=rion/\w+ hp=\d+ overload=(\d+)", text)]


def start_match(dev: Device, card: int, player_id: str) -> bool:
    base = count(rf"match_start player={player_id} ")
    dev.tap(CARD_X[card], CARD_Y)
    return wait_count(rf"match_start player={player_id} ", base, 15)


def back_to_select(dev: Device) -> bool:
    base = count(r"select_screen")
    dev.tap_btn("select")
    ok = wait_count(r"select_screen", base, 10)
    time.sleep(1.0)
    return ok


def latest_player_hp() -> int:
    vals = re.findall(r"\[QA_SNAPSHOT\] fps=\d+ player=rion/\w+ hp=(\d+)",
                      logcat())
    return int(vals[-1]) if vals else -1


def restart_match(dev: Device) -> bool:
    # Logcat buffer rotates, so match_start counts can stall; verify the
    # restart by Rion returning to full HP in QA_SNAPSHOT instead.
    deadline = time.time() + 30
    while time.time() < deadline:
        dev.tap_btn("restart")
        time.sleep(2.5)
        if latest_player_hp() >= 100:
            time.sleep(0.8)
            return True
    return latest_player_hp() >= 100


def tap_until_state(dev: Device, btn: str, pattern: str,
                    timeout: float = 25.0) -> bool:
    """Tap like a player until the state really happens (taps landing
    while hurt/busy are dropped by the game, and the emulator runs at
    a few FPS, so fixed single taps are not reliable evidence)."""
    base = count(pattern)
    deadline = time.time() + timeout
    while time.time() < deadline:
        dev.tap_btn(btn)
        if wait_count(pattern, base, 1.6):
            return True
    return count(pattern) > base


def survive_wait(dev: Device, seconds: float) -> None:
    """Wait while defending/retreating so the CPU does not KO Rion
    during long Overload/shield waits on the slow emulator."""
    end = time.time() + seconds
    while time.time() < end:
        dev.hold_btn("defend", 900)
        if time.time() < end:
            dev.hold_btn("left", 500)


def combo_attempt(dev: Device) -> bool:
    """Hold right to close distance, then tap attack x4 (buffered combo)."""
    dev.hold_btn("right", 1100)
    time.sleep(0.3)
    before = len(player_states(logcat()))
    deadline = time.time() + 25
    while time.time() < deadline:
        dev.tap_btn("attack")
        time.sleep(0.55)
        if "attack4" in player_states(logcat())[before:]:
            break
    time.sleep(1.0)
    seq = player_states(logcat())[before:]
    print(f"[QA] combo states: {seq}", flush=True)
    return has_subsequence(seq, ["attack1", "attack2", "attack3", "attack4"])


def skill3_attempt(dev: Device) -> dict[str, bool]:
    out = {"transform": False, "cross": False, "beam": False, "overheat": False}
    out["transform"] = tap_until_state(
        dev, "special", r"side=player id=rion state=skill3_transform", 25)
    if not out["transform"]:
        return out
    time.sleep(1.0)
    before = len(player_states(logcat()))
    deadline = time.time() + 20
    while time.time() < deadline:
        dev.tap_btn("attack"); time.sleep(0.7)
        if has_subsequence(player_states(logcat())[before:],
                           ["skill3_cross1", "skill3_cross2"]):
            break
    seq = player_states(logcat())[before:]
    out["cross"] = has_subsequence(seq, ["skill3_cross1", "skill3_cross2"])
    dev.shot("06-skill3-cross")
    # Wait for Overload > 100 (hover+skill3 gain), then re-activate = beam.
    deadline = time.time() + 25
    while time.time() < deadline:
        vals = snapshot_overloads(logcat())
        if vals and vals[-1] > 100:
            break
        dev.hold_btn("defend", 800)
    out["overheat_base"] = count(r"side=player id=rion state=overheat")
    base = count(r"side=player id=rion state=skill3_beam")
    deadline = time.time() + 20
    while time.time() < deadline and count(
            r"side=player id=rion state=skill3_beam") <= base:
        dev.tap_btn("special")
        time.sleep(0.6)
        dev.shot("07-core-beam")
    out["beam"] = count(r"side=player id=rion state=skill3_beam") > base
    # Base phải lấy TRƯỚC khi bắn beam (overheat_base): beam chỉ 0.83s,
    # lấy base sau beam dễ đếm hụt log overheat đã ghi.
    out["overheat"] = wait_count(r"side=player id=rion state=overheat",
                                 out["overheat_base"], 10)
    dev.shot("08-overheat")
    return out


def main() -> int:
    dev = Device()
    BUILD.mkdir(exist_ok=True)
    record_proc = subprocess.Popen(
        ["adb", "shell", "screenrecord", "--bit-rate", "8000000",
         "--time-limit", "170", "/sdcard/qa-gameplay.mp4"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1.0)
    try:
        # --- Select Rion, enter fight -------------------------------------
        ok = start_match(dev, 3, "rion")
        record("select_rion_enter_fight", ok)
        time.sleep(1.5)
        dev.shot("01-fight-start")

        # --- Movement + jump ----------------------------------------------
        base = count(r"side=player id=rion state=run")
        dev.hold_btn("right", 900)
        record("move_right", wait_count(r"side=player id=rion state=run", base, 6))
        record("jump", tap_until_state(
            dev, "jump", r"side=player id=rion state=jump_up", 20))
        time.sleep(1.5)
        # Walk backward + roll + block (basic animation coverage)
        base = count(r"side=player id=rion state=run")
        dev.hold_btn("left", 900)
        record("walk_backward", wait_count(
            r"side=player id=rion state=run", base, 6))
        record("roll_dash", tap_until_state(
            dev, "roll", r"side=player id=rion state=roll", 20))
        time.sleep(1.0)
        base = count(r"side=player id=rion state=defend")
        deadline = time.time() + 20
        while time.time() < deadline and count(
                r"side=player id=rion state=defend") <= base:
            dev.hold_btn("defend", 1500)
        record("block_defend",
               count(r"side=player id=rion state=defend") > base)

        # --- Combo 4 in order (retry once via restart) ---------------------
        ok = combo_attempt(dev)
        dev.shot("02-combo")
        if not ok:
            base = count(r"match_start player=rion ")
            dev.tap_btn("restart")
            wait_count(r"match_start player=rion ", base, 10)
            time.sleep(1.0)
            ok = combo_attempt(dev)
        record("combo4_order", ok)
        hits = count(r"\[QA_HIT\] attacker=rion")
        record("combo_hits_registered", hits > 0, f"rion_hits={hits}")

        # --- Skill 1 hover on / move / off ---------------------------------
        record("skill1_hover_on", tap_until_state(
            dev, "skill1", r"side=player id=rion state=skill1_on", 25))
        time.sleep(0.8)
        base = count(r"side=player id=rion state=hover_move")
        dev.hold_btn("right", 900)
        record("skill1_hover_move",
               wait_count(r"side=player id=rion state=hover_move", base, 6))
        dev.shot("03-hover")
        record("skill1_hover_off", tap_until_state(
            dev, "skill1", r"side=player id=rion state=skill1_off", 25))
        time.sleep(1.0)

        # --- Overload rises in hover, decays after --------------------------
        vals = snapshot_overloads(logcat())
        record("overload_snapshot_seen", len(vals) > 0, f"values={vals[-6:]}")

        # --- Skill 2 shield + disappear (HP đầy, Quá Tải 0%: khiên tự tan
        # sau 8s draft kể cả không chuyển hóa; cast lại ở case stack) ---------------------------
        restart_match(dev)
        record("skill2_shield_cast", tap_until_state(
            dev, "skill2", r"side=player id=rion state=skill2\b", 25))
        time.sleep(0.4)
        dev.shot("04-shield")
        base = count(r"side=player id=rion state=skill2_disappear")
        cast_at = time.time()
        deadline = cast_at + 16
        while time.time() < deadline and count(
                r"side=player id=rion state=skill2_disappear") <= base:
            survive_wait(dev, 2.0)
        elapsed = time.time() - cast_at
        record("skill2_shield_disappear",
               count(r"side=player id=rion state=skill2_disappear") > base
               and elapsed <= 16.0,
               f"elapsed={elapsed:.1f}s duration_draft=8s")

        # --- Skill 3: fresh HP, hover on -> transform/cross/beam/overheat ----
        restart_match(dev)
        tap_until_state(dev, "skill1",
                        r"side=player id=rion state=skill1_on", 25)
        time.sleep(1.0)
        res = skill3_attempt(dev)
        if not res["beam"]:
            restart_match(dev)
            tap_until_state(dev, "skill1",
                            r"side=player id=rion state=skill1_on", 25)
            time.sleep(1.0)
            res = skill3_attempt(dev)
        record("skill3_transform", res["transform"])
        record("skill3_cross_combo", res["cross"])
        record("skill3_core_beam", res["beam"])
        record("overheat_after_beam", res["overheat"])
        # Overheat lockout ~5s then recovery to a free state.
        time.sleep(6.0)
        tail = player_states(logcat())[-6:]
        record("overheat_recovery",
               any(s in ("idle", "run", "hover_idle", "hover_move") for s in tail),
               f"tail={tail}")
        dev.shot("09-after-overheat")

        # --- Special cases: Skill3 off <100, shield stack, Overheat at 100 ---
        restart_match(dev)
        tap_until_state(dev, "special",
                        r"side=player id=rion state=skill3_transform", 25)
        time.sleep(1.2)
        record("skill3_off_below_100", tap_until_state(
            dev, "special", r"side=player id=rion state=skill1_off", 25))
        time.sleep(1.0)
        # Shield stack on a fresh match: the Skill3-off case can leave
        # Rion near death and CPU hits drop every Skill2 tap (observed
        # 30/12: death during stack taps). Cast, wait out the 6s
        # cooldown while the 8s shield is still up, then cast again so
        # giáp ảo really stacks and the duration refreshes.
        restart_match(dev)
        cast1 = tap_until_state(dev, "skill2",
                                r"side=player id=rion state=skill2\b", 25)
        survive_wait(dev, 6.5)
        record("skill2_stack_recast", cast1 and tap_until_state(
            dev, "skill2", r"side=player id=rion state=skill2\b", 30))
        dev.shot("05-shield-stack")
        # Overload to 100 with Skill3 OFF (hover only) -> Overheat lockout.
        restart_match(dev)
        tap_until_state(dev, "skill2",
                        r"side=player id=rion state=skill2\b", 25)
        tap_until_state(dev, "skill1",
                        r"side=player id=rion state=skill1_on", 25)
        base = count(r"side=player id=rion state=overheat")
        deadline = time.time() + 60
        while time.time() < deadline and count(
                r"side=player id=rion state=overheat") <= base:
            survive_wait(dev, 3.0)
        record("overheat_at_100_skill3_off",
               count(r"side=player id=rion state=overheat") > base)
        dev.shot("08b-overheat-100")
        survive_wait(dev, 8.0)

        # Rotate screen recording (Android caps screenrecord at 180s).
        adb("shell", "pkill", "-INT", "screenrecord")
        time.sleep(2.0)
        sh("adb", "pull", "/sdcard/qa-gameplay.mp4",
           str(BUILD / "qa-gameplay-part1.mp4"), timeout=120)
        subprocess.Popen(
            ["adb", "shell", "screenrecord", "--bit-rate", "8000000",
             "--time-limit", "170", "/sdcard/qa-gameplay.mp4"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(1.0)

        # --- SFX markers ------------------------------------------------------
        sfx = sorted(set(re.findall(r"\[QA_SFX\] (\w+)", logcat())))
        record("sfx_played", len(sfx) >= 3, f"sfx={sfx}")

        # --- Regression: 3 old characters + CPU Rion -------------------------
        for card, pid, cpu_id in [(0, "fire_knight", "wind_hashashin"),
                                  (1, "wind_hashashin", "ground_monk"),
                                  (2, "ground_monk", "rion")]:
            if not back_to_select(dev):
                record(f"regression_{pid}", False, "back_to_select failed")
                continue
            ok = start_match(dev, card, pid)
            time.sleep(1.2)
            dev.hold_btn("right", 700)
            atk = tap_until_state(
                dev, "attack", rf"side=player id={pid} state=attack1", 25)
            record(f"regression_{pid}", ok and atk, f"cpu={cpu_id}")
            dev.shot(f"10-{pid}")
            if cpu_id == "rion":
                cpu_states = re.findall(
                    r"\[QA_EVENT\] state side=cpu id=rion state=(\w+)", logcat())
                deadline = time.time() + 20
                while time.time() < deadline and not any(
                        s not in ("idle",) for s in cpu_states):
                    time.sleep(1.0)
                    cpu_states = re.findall(
                        r"\[QA_EVENT\] state side=cpu id=rion state=(\w+)",
                        logcat())
                record("cpu_rion_active",
                       any(s not in ("idle",) for s in cpu_states),
                       f"cpu_states={sorted(set(cpu_states))}")
                dev.shot("11-cpu-rion")
    finally:
        adb("shell", "pkill", "-INT", "screenrecord")
        time.sleep(2.0)
        sh("adb", "pull", "/sdcard/qa-gameplay.mp4",
           str(BUILD / "qa-gameplay.mp4"), timeout=120)
        try:
            record_proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            record_proc.kill()

    # --- Crash / ANR / perf evidence --------------------------------------
    text = logcat()
    (BUILD / "logcat.txt").write_text(text, errors="ignore")
    crash = re.findall(
        r"FATAL EXCEPTION|Application Not Responding|ANR in |"
        r"Process com\.hao\.elementalsfighting.*has died", text)
    record("no_crash_anr", not crash, f"matches={crash[:3]}")
    pid = adb("shell", "pidof", PKG).strip()
    record("process_alive", bool(pid), f"pid={pid}")
    fps = [int(v) for v in re.findall(r"\[QA_SNAPSHOT\] fps=(\d+)", text)]
    record("fps_snapshot", bool(fps),
           f"fps_min={min(fps) if fps else '-'} fps_max={max(fps) if fps else '-'} "
           f"samples={len(fps)}")
    gfx = adb("shell", "dumpsys", "gfxinfo", PKG, timeout=120)
    (BUILD / "gfxinfo.txt").write_text(gfx, errors="ignore")
    video = BUILD / "qa-gameplay.mp4"
    part1 = BUILD / "qa-gameplay-part1.mp4"
    total_video = sum(v.stat().st_size for v in (video, part1) if v.is_file())
    record("video_recorded", total_video > 100_000,
           f"bytes_total={total_video}")

    lines = [f"{'PASS' if ok else 'FAIL'} {case} {detail}".rstrip()
             for case, ok, detail in RESULTS]
    (BUILD / "qa-results.txt").write_text("\n".join(lines) + "\n")
    print("\n".join(lines), flush=True)
    failed = [c for c, ok, _ in RESULTS if not ok]
    print(f"[QA] {len(RESULTS) - len(failed)}/{len(RESULTS)} PASS"
          + (f" FAILED={failed}" if failed else ""), flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
