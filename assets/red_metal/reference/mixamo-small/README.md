# Red Metal motion reference trial (Mixamo-compatible + mocap skeleton)

Date: 2026-12-25 (Asia/Ho_Chi_Minh). Trial only; pilot PR #200 is kept for A/B.

## What was tried
- Mixamo official: animation download requires an Adobe ID sign-in; no fake account was created and no money spent. Browser sign-in check still needed by Lead if an Adobe ID is already available.
- Hadukis free Mixamo-compatible pack (idle/walk/punch, FBX+GLB, standard Mixamo skeleton): https://hadukis.itch.io/survival-animation-pack-free
  License on page: free for commercial/non-commercial projects; reselling/redistributing files is not allowed; idle/walk adapted from 100STYLE (Ian Mason, Sebastian Starke, Taku Komura; retarget Daniel Holden), CC BY 4.0. Because redistribution is not allowed, Hadukis preview images are NOT staged in this repo package; download the free pack in a browser for the FBX/GLB.
- Fallback used for this staged package: CMU Graphics Lab Motion Capture Database clip 143_23 (punching/kicking), BVH conversion mirror una-dinosauria/cmu-mocap. CMU terms: data free for research/commercial products; do not resell the data directly even converted. Credit: "The data used in this project was obtained from mocap.cs.cmu.edu" (NSF EIA-0196217).

## Derived reference in this folder
Skeleton FK parsed from BVH, sampled every 4 frames (120fps -> 30fps), punch peak at source frame 312, window 29 sampled frames. Side projection along punch direction, ground line locked (red), root/hips marked orange, feet marked blue/green. This is a motion/timing reference only: proportions are the mocap subject, not Red Metal. Content must onion-skin/redraw Red Metal identity, lock canvas/root/baseline, keep planted foot, add mechanical weight; do not trace skeleton proportions 1:1.

Files + SHA-256:
- contact-sheet.png ba1a627adc3923ca3a3a29af73f85bd2d7ae874e88ebb5d0be027ac6178a9ef7
- keyframe-00.png 3ee5ab6c43dc02a6748ffe3e9039d009045c89d17ee13892223f0d9a6640922e
- keyframe-07.png dcd1ebff7695dd5fc8eb9d59f7e235243905fa2ac724b9ac2c1be045dcfd643c
- keyframe-14.png 3c9fc1de86018721e2f7cf82ff3a9f6cc69f197f5a220ce7c878b67f6bd2e570
- keyframe-16.png 35e2b0bec590e021d500cbd9e81eba515807f649a944b54f32795fce0094ef7c
- keyframe-24.png 4f7910caca5658392c7d19c01041883f75b6917b64fcc56107d2efe0b7fec2cb
- punch-skeleton-slow.gif a84d2296a80fd4b7e58413d6d4637e4816ffb98f9d9f781630799c3368c4208a

## Next
A/B Attack01: A = current pilot PR #200; B = Mixamo/mocap-frame + onion-skin redraw. QA visual gate: identity, planted foot/no slide, hip->shoulder->arm chain, slow preview + contact sheet root/feet.
