#!/usr/bin/env python3
"""Import Rion v2 assets (RION_RED_CORE_2D) into fixed game paths.

Game code only reads fixed paths: assets/rion/<anim>/NN.png,
assets/vfx/rion_<effect>/NN.png, assets/audio/rion/*.wav, assets/ui/rion/*.
Source pack v2: 76 animations/532 frames, 45 VFX, 41 WAV+OGG, UI/HUD.
QA note: skill2_disappear is visual FAIL in pack v2 and is deliberately
NOT imported/used; shield disappearance in game uses Shield/shield_idle
VFX + skill2_activation sprite instead. skill3 ultimate beam has the
character in all 10 frames.
Re-running replaces the Rion destinations wholesale so no v1 asset remains.
"""
import shutil
import sys
from pathlib import Path

from PIL import Image

pack = Path.home() / "workspace/your_files/elementals-characters/RION_RED_CORE_2D"
repo = Path.home() / "workspace/elementals-rion-integration"
if not pack.is_dir():
    sys.exit(f"pack v2 not found: {pack}")

# game anim -> pack v2 animation dir (02_ANIMATIONS/<group>/<anim>)
smap = {
    "idle": "Idle/idle",
    "run": "Movement/run",
    "jump_up": "Movement/jump_ascent",
    "jump_down": "Movement/jump_descent",
    "roll": "Movement/dash_forward",
    "defend": "Movement/guard",
    "hurt": "Hit_Reactions/hit_light",
    "death": "Defeat/death",
    "attack1": "Basic_Attacks/attack1_jab_right",
    "attack2": "Basic_Attacks/attack2_jab_left",
    "attack3": "Basic_Attacks/attack3_cross_right",
    "attack4": "Basic_Attacks/attack4_palm_laser",
    "skill1_on": "Skill_01/skill1_ground_to_hover",
    "skill1_off": "Skill_01/skill1_shutdown",
    "skill2": "Skill_02/skill2_activation",
    "skill3_transform": "Skill_03/skill3_transform",
    "skill3_cross1": "Skill_03/skill3_cross_right",
    "skill3_cross2": "Skill_03/skill3_cross_left",
    "skill3_beam": "Skill_03/skill3_ultimate_beam",
    "overheat": "Skill_03/skill3_overheat_immobilized",
    "hover_idle": "Skill_01/skill1_hover_idle",
    "hover_move": "Skill_01/skill1_hover_forward",
    "intro": "Victory/intro",
    "victory": "Victory/victory",
    "land": "Movement/landing",
    "knockback": "Hit_Reactions/knockback",
    "walk": "Movement/walk_forward",
}
# game vfx suffix -> pack v2 VFX dir (03_VFX/<group>/<effect>)
vmap = {
    "fist_trail": "Basic_Attacks/punch_trail",
    "impact": "Basic_Attacks/hit_spark",
    "laser_beam": "Basic_Attacks/laser_projectile",
    "shield_hex": "Shield/shield_idle",
    "thruster_flame": "Hover_Engine/jet_exhaust",
    "overload_tier1": "Overload/overload_tier1",
    "overload_tier2": "Overload/overload_tier2",
    "overload_tier3": "Overload/overload_tier3",
    "overload_tier4": "Overload/overload_tier4",
    "overheat_smoke_sparks": "Overload/overheat_smoke_sparks",
    "core_beam": "Ultimate/ultimate_beam",
    "transform_burst": "Ultimate/limiter_disengage",
}
# game sfx name -> pack v2 audio file (04_AUDIO/<group>/<name>.wav)
amap = {
    "punch_light": "Combat/jab_right.wav",
    "punch_heavy": "Combat/heavy_punch.wav",
    "laser": "Combat/laser_fire.wav",
    "shield_cast": "Skills/shield_pulse.wav",
    "shield_hit": "Skills/shield_impact.wav",
    "thruster_loop": "Reactor/hover_loop.wav",
    "transform": "Skills/limiter_disengage.wav",
    "core_beam": "Skills/ultimate_beam.wav",
    "overheat_alarm": "Overload/critical_alarm.wav",
    "hurt": "Character/hurt_light.wav",
    "death": "Character/death.wav",
    "ui_select": "Character/ui_select.wav",
    "victory_sting": "Character/victory_sting.wav",
}
# game ui file -> pack v2 UI file (05_UI/...)
umap = {
    "portrait.png": "Portraits/portrait.png",
    "avatar.png": "Portraits/avatar.png",
    "character-select.png": "Portraits/character_select.png",
    "icons/passive.png": "Skill_Icons/passive.png",
    "icons/skill1.png": "Skill_Icons/skill1.png",
    "icons/skill2.png": "Skill_Icons/skill2.png",
    "icons/skill3.png": "Skill_Icons/skill3.png",
}


def clean(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True)


def import_frames(src_dir: Path, out: Path) -> int:
    frames = sorted(src_dir.glob("frame_*.png"))
    if not frames:
        sys.exit(f"no frames in {src_dir}")
    clean(out)
    for i, f in enumerate(frames):
        Image.open(f).convert("RGBA").save(out / f"{i:02d}.png", optimize=True)
    return len(frames)


total = 0
for dst, src in smap.items():
    n = import_frames(pack / "02_ANIMATIONS" / src, repo / "assets/rion" / dst)
    total += n
    print("anim", dst, "<-", src, n)
# Drop any stale v1 anim dirs not in the v2 map.
for d in (repo / "assets/rion").iterdir():
    if d.is_dir() and d.name not in smap:
        shutil.rmtree(d)
        print("removed stale anim", d.name)

for dst, src in vmap.items():
    n = import_frames(pack / "03_VFX" / src, repo / "assets/vfx" / f"rion_{dst}")
    print("vfx", dst, "<-", src, n)
for d in (repo / "assets/vfx").iterdir():
    if d.is_dir() and d.name.startswith("rion_") and d.name[5:] not in vmap:
        shutil.rmtree(d)
        print("removed stale vfx", d.name)

clean(repo / "assets/audio/rion")
for dst, src in amap.items():
    f = pack / "04_AUDIO" / src
    if not f.is_file():
        sys.exit(f"audio missing: {f}")
    shutil.copy2(f, repo / "assets/audio/rion" / f"{dst}.wav")
print("audio", len(amap))

clean(repo / "assets/ui/rion")
(repo / "assets/ui/rion/icons").mkdir(parents=True, exist_ok=True)
for dst, src in umap.items():
    f = pack / "05_UI" / src
    if not f.is_file():
        sys.exit(f"ui missing: {f}")
    im = Image.open(f).convert("RGBA")
    im.thumbnail((512, 512) if "/" not in dst else (256, 256))
    im.save(repo / "assets/ui/rion" / dst, optimize=True)
print("ui", len(umap))
print("sprite frames", total)
print("skill2_disappear: NOT imported (pack v2 visual FAIL)")
