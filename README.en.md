# MianLing 3.2.5

AI facial preparation, repair, rigging, ARKit expressions and facial motion capture for Blender.

**Preview candidate, not a certified cross-platform release.** This repository is updated from the 3.2.5 realistic-face local build. The 3.2.5 code/translation/data provenance review and a fresh native Blender CI matrix are still pending.

## Install the universal ZIP

1. Obtain `ai_face_prep-3.2.5.zip` from Releases after publication, not the GitHub-generated source archive.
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

The build script uses Python 3.11+ and writes the universal archive and a SHA-256 checksum to `dist/`.
The GitHub workflow validates, installs, enables and disables the same ZIP on native Blender builds. Registration tests do not establish geometry, rig, mocap or GUI compatibility. See [compatibility](docs/COMPATIBILITY.md).

## Changes in 3.2.5 (since 3.1.4)

- 3.2.0 realistic-face adaptation: coincident-vertex weld detection, NumPy face projection (painted eye aperture, iris, lash line, lip line), eyeball fitting, pinched-lip vertex separation and the Model type selector.
- 3.2.1 closed-lip rim fix for non-manifold mouth corners; 3.2.2 rigid eyeball shape-key correction, inner-lip UV fix and dead-proxy direct fallback with Chinese network diagnostics; 3.2.3 spherical eyelid blink, canthus fold cleanup and jaw tear detection; 3.2.4 eyeballs filling the aperture, eyelid wrap and local eye subdivision; 3.2.5 eye-subdivision hole fix, small canthus-hole sealing and monotonic jaw weights to prevent lower-lip fold-over.
- Retains 3.1.4 tongue/eyelash work, 3.1.3 dental/adaptive policies and 3.1.2 oral cleanup.
- Optional cloud API requests honor Blender's global online-access setting.

## License and provenance

GPL-3.0-or-later derivative based on Faceit 2.3.73 (Fynn Braren) and the input AI Face Prep package (AI Modeling Studio). Not an official Faceit release. The full original notices and source are retained. Publication must await a review of code, translated text, embedded data and corresponding-source obligations. Original assets remain excluded.
See [NOTICE](NOTICE.md), [LICENSE](LICENSE), [asset inventory](ASSET_INVENTORY.csv) and [release review](RELEASE_REVIEW.json).
