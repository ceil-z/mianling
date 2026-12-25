# MianLing 3.2.11

AI facial preparation, repair, rigging, ARKit expressions and facial motion capture for Blender.

**Preview candidate, not a certified cross-platform release.** This repository ships the 3.2.11 oral/smile/weights/diagnostics workflow. Maintainer ceil-z approved the resource-free 3.2.11 publication on 2026-12-26 (see `RELEASE_REVIEW.json`); the public release excludes the original 16 binding resources. A fresh native Blender CI matrix has not run yet; local headless Blender 5.0.0 validation is recorded in `TEST_REPORT.md`.

## Install the universal ZIP

1. Obtain `ai_face_prep-3.2.11.zip` from Releases after publication, not the GitHub-generated source archive.
2. In Blender 4.2+, choose Edit → Preferences → Add-ons → Install from Disk. Select the ZIP without unpacking it.
3. Enable MianLing and open its N-sidebar panel. Keep only one MianLing version enabled.
4. To enable binding and baking, select a lawfully acquired compatible Faceit 2.3.73 `resources` directory in add-on preferences. The preview release excludes the original 16 unreviewed rig/expression/preset assets. Facial repair may be tested independently.

One universal add-on ZIP uses Blender's bundled Python and NumPy. No separate system Python, pip installation, native wheels or external Faceit add-on are required for ordinary installation. Optional Rigify-dependent features may require Rigify. Intel Macs require an official Blender 4.x build; Blender 5.x is Apple Silicon only on macOS.

## Realistic-face workflow notes

- Start with an untouched copy of the original GLB and run steps 1–4. Keep Model type on Auto or choose Realistic; changing it requires re-running diagnosis.
- Eyelash mode Auto preserves painted eyelashes on realistic textured eyes; choose "rebuild" only if procedural lashes are wanted.
- Eyelid wrapping, local eye subdivision and jaw weights are generated geometry: regenerate from the original GLB copy. Already-bound projects can use step 2 to apply rigid eyeball shape-key correction, spherical blink and inner-lip UV fixes in place.
- Sandbox and real Blender behaviour may differ. Known residuals (small mouth-corner point, small inner-canthus wedge) are listed in TEST_REPORT.md; verify in Blender with a copy of the original model.

## Mobile facial motion capture (Android / iOS)

| Platform | Companion app | MianLing receiver | Default UDP port |
| --- | --- | --- | --- |
| Android | OpenFaceMocap v2.1.0-alpha2 | Live Link Face (test v6 output first) | 21111 |
| iOS / iPadOS | [Live Link Face (App Store)](https://apps.apple.com/app/live-link-face/id1495370836) | Live Link Face (ARKit mode) | 21111 |

Android users can try the front-camera capture app OpenFaceMocap in its **Live Link Face v6** output mode. It is an alpha build and end-to-end interoperability is not yet verified. The inspected APK identifies itself as MIT-licensed; its complete source, copyright/license notices and dependency redistribution rights still need to be supplied and reviewed. Once cleared, its source and APK can be published alongside MianLing as a separately licensed companion project. Obtain the APK only from an authorized distribution channel.

iPhone/iPad users can install Epic Games' free Live Link Face from the App Store and choose **Live Link (ARKit)**, not MetaHuman Animator. With the phone and Blender on the same local network, send to the computer IP and UDP port `21111`, select MianLing's Live Link Face receiver, confirm live tracking, and import the recorded OSC data after stopping the receiver to generate animation keyframes. A prepared and mapped facial rig is required.

MianLing's source candidate uses GPL-3.0-or-later. The Android companion has its own license and the third-party iOS application is not part of the open-source distribution. See [mobile setup and publication notes](docs/MOBILE_MOCAP.md).

## Build / test

```sh
python -m pip install -r requirements-dev.txt
python scripts/run_unit_tests.py
python scripts/build_release.py
```

The build script uses Python 3.11+ and writes the universal resource-free archive (`dist/ai_face_prep-3.2.11.zip`) and a SHA-256 checksum to `dist/`.
The GitHub workflow validates, installs, enables and disables the same ZIP on native Blender builds. Registration tests do not establish geometry, rig, mocap or GUI compatibility. See [compatibility](docs/COMPATIBILITY.md).

## Changes in 3.2.11

- Multi-jaw tongue corridor envelope (jawOpen 0.35–1.00) and split arc correctives (`ai_tongue_arc` low jaw + `ai_tongue_arc_jaw` high jaw).
- Smile crease self-check (`core/smile_guard.py`, Laplacian smoothing of the displacement field with best-state rollback) and idempotent magnitude-cap chin protection.
- New operators: `aifaceprep.refine_bound_mouth` (in-place mouth refine on a bound mesh), `aifaceprep.clean_weights_safe` (BONE_DEFORM only, verifies non-bone groups are preserved, refuses while bound), `aifaceprep.export_diagnostics` (`afp.diagnostics/1` JSON; optional auto-export after one-click).
- Offline palette selects the purple-skin branch by colour features instead of character names.
- 108 pure-Python tests pass (adds `tests/test_p2_refinements.py`, 18 tests).
- Includes the 3.2.6–3.2.10 local-fork work: mouthClose rebuild, face bone weight cleanup, REST-neutralised source armature, generic animal support, headless A2F frame-rate fix and eyelid squint/wide coupling.

## Changes in 3.2.5 (since 3.1.4)

- 3.2.0 realistic-face adaptation: coincident-vertex weld detection, NumPy face projection (painted eye aperture, iris, lash line, lip line), eyeball fitting, pinched-lip vertex separation and the Model type selector.
- 3.2.1 closed-lip rim fix for non-manifold mouth corners; 3.2.2 rigid eyeball shape-key correction, inner-lip UV fix and dead-proxy direct fallback with Chinese network diagnostics; 3.2.3 spherical eyelid blink, canthus fold cleanup and jaw tear detection; 3.2.4 eyeballs filling the aperture, eyelid wrap and local eye subdivision; 3.2.5 eye-subdivision hole fix, small canthus-hole sealing and monotonic jaw weights to prevent lower-lip fold-over.
- Retains 3.1.4 tongue/eyelash work, 3.1.3 dental/adaptive policies and 3.1.2 oral cleanup.
- Optional cloud API requests honor Blender's global online-access setting.

## License and provenance

GPL-3.0-or-later derivative based on Faceit 2.3.73 (Fynn Braren) and the input AI Face Prep package (AI Modeling Studio). Not an official Faceit release. The full original notices and source are retained. Publication must await a review of code, translated text, embedded data and corresponding-source obligations. Original assets remain excluded.
See [NOTICE](NOTICE.md), [LICENSE](LICENSE), [asset inventory](ASSET_INVENTORY.csv) and [release review](RELEASE_REVIEW.json).
