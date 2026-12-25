# Red Metal Attack01 motion reference v2 — strong boxing cross

Date: 2026-12-25 (Asia/Ho_Chi_Minh). This replaces the rejected v1 CMU 143_23 reference for drawing Attack01 B. Hào rejected v1 at 19:37+07: punching hand looked like scratching/hooking and the pose looked soft/effeminate. Do not use `mixamo-small/` as the pose standard.

## Source and license
- Selected clip: CMU Graphics Lab Motion Capture Database subject 14, trial 02 (`14_02`, boxing), BVH conversion mirror `una-dinosauria/cmu-mocap`, path `data/014/14_02.bvh`.
- CMU terms: data free for research/commercial products; do not resell the data directly even converted. Required credit: "The data used in this project was obtained from mocap.cs.cmu.edu" (NSF EIA-0196217).
- Mixamo official download still requires Adobe ID sign-in; no fake account/no money. Hadukis Mixamo-compatible punch was not staged because its license forbids reselling/redistributing files.
- ACCAD/Open Motion Project martial-arts punches are CC BY 3.0, but direct BVH/FBX export requires browser/studio handling; this v2 package uses CMU derived skeleton/silhouette only, no raw BVH staged.

## Selected window and measured pose
- Right cross peak: source frame 4952. Rendered window: source frames 4880–5048 sampled every 4 frames (120 fps -> 30 fps), 43 frames.
- Side projection along punch direction; ground line locked red; root/hips orange; feet blue/green; punching arm/fist red; guard fist blue.
- At peak: reach 0.58 x body height, elbow angle 159 degrees (near-straight, not hooked), torso upright factor 0.95, guard hand stays at chin/chest, rear foot remains grounded as pivot, front leg braced, hips/shoulders rotate into the cross, then retracts to guard by keyframe-34/42.
- This is motion/timing reference only. Proportions are the mocap subject, not Red Metal. Redraw/onion-skin Red Metal identity; do not trace skeleton proportions 1:1.

## How Content must use it for 7-frame Attack01 B
Map phases, do not copy the soft v1 timing:
1. Guard: keyframe-00/09 — staggered stance, both fists guard, torso upright.
2. Load: keyframe-15 — rear-foot pivot starts, hips coil, punching elbow stays tucked (not flared/scratching).
3. Extension: between keyframe-15 and keyframe-18 — hip -> chest/shoulder -> straight arm on shoulder axis.
4. Impact: keyframe-18 — fist at full reach, elbow near-straight, chin tucked, guard fist at face, rear heel pivoted but toe grounded, front knee braced.
5. Hold/follow-through: keyframe-21 — short mechanical stop, no torso fold.
6. Retract: keyframe-26 — elbow bends only while pulling straight back to guard.
7. Guard/next combo: keyframe-34/42 — upright guard, weight settled, ready for Attack02.

FAIL criteria: hooked/scratching hand path, elbow bent at impact, flared elbow, soft/effeminate stance, torso folding, rear foot lifting/extending ballet-style, guard hand dropping, root sliding while feet planted.

## Files + SHA-256
- contact-sheet.png 89b0385a293522a8131ab539941ffc45ccc971fe942de1dec3a34221a788aae6
- keyframe-00.png 2284dff3df0372e4963e46c5f3fc30125fac120250715acf2f768475edd56666
- keyframe-09.png f13be3eeaada173f7e5e79eae5b49e93f21fe6e9938b6c82464ddcdde0a1f64f
- keyframe-15.png bf1cad4566d34fbcaffc7c931c62aecd6ee2da8a235d8dae4859151f28168ec7
- keyframe-18.png 08f15dc97df4fd0f9daa68300f8cba2244cb0a0957f8ba47b47d1a54f9c04962
- keyframe-21.png 0322462fafe64daf6fdd260bd29f0eab26f6b4fed0d5c2dfcdd39699aa74b7c3
- keyframe-26.png 3a81740a84d175837199a9586f7fa8946946b82265ae53f207c6e8b4f37eaff8
- keyframe-34.png 598626f61b30732822edde850a10bcb3b7c766612f26a1187822e5900fa6e4cf
- keyframe-42.png 57aebe92fd21cfbb5c8e9d21219830446905933cebbc6f14144592f7050773bd
- punch-silhouette-slow.gif ea48e2e21d4ba0b7ef97eead92372ee7976ff96b1ad79f06e57e254bb114bcc7
