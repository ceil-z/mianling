> 历史记录：本文件为 3.1.4 候选的本地构建报告；3.2.5 的变更与验证范围见 docs/RELEASE_NOTES.md、addon/ai_face_prep/TEST_REPORT.md 与 docs/COMPATIBILITY.md。

# 本次本地构建记录 / Local build report

- Baseline: original MianLing 3.1.4 local archive.
- Environment: Linux x86_64, Python 3.13.5, NumPy 2.3.5.
- 55/55 standalone tests passed: original 52 + 3 online-access tests.
- Python 3.11 grammar check passed on all Python sources (parsed using Python 3.13.5; no actual Python 3.11 execution).
- GitHub workflow and issue-template YAML parsed; workflows NOT executed.
- Universal ZIP built with 129 files; root manifest/version match, CRC, byte-level source match and SHA-256 passed.
- Repeat build in same environment produced identical SHA-256.
- Incorrect tag, accidental private resources and pending publication review were rejected.
- Case-insensitive names and Windows path names checked.
- 16 original resource files checked byte-for-byte against source inventory and kept outside repository and release.
- Existing repair/binding/tongue/eyelash geometry modules unchanged from 3.1.4.
- Only original README, NOTICE, manifest comments and optional cloud planner changed; three cloud-permission tests and release tooling added.
- Release ZIP SHA-256: `87168fa094e45c251449f996e5b162e5e7be736ebf514194d055d4739c980a30`.

**Not tested:** actual Blender registration, Blender's official CLI validator, Mac/Windows native runtime,
GPU, real mesh edits, binding/baking, animation and mocap. The configured GitHub Actions matrix
has not run. No online GitHub release exists. Source/translation/data rights review is still pending.
This is a distribution candidate, not a certification.

## 手机面捕文档补充 / Mobile documentation refresh
- 本次仅更新文档及许可说明、增加手机面捕指南、将原样安卓 APK 放入本地专用区；没有修改插件 Python 代码、manifest 或发布工作流。
- 使用原构建脚本重新生成统一 Blender ZIP，更新 SHA-256：`7fcb141e99355d03301d8dc2968433f91016481d58f3c5227c19fee1d38435a0`。
- 原安卓 APK SHA-256：`e3b12462990a6e5aa76d5c06e2b1e9f11071020f610399669785ec88023b58f9`。
- 原报告中的测试是前一次构建的结果。本次重新检查 ZIP 完整性、Python 源码字节一致性和 APK 隔离；未运行 Blender、安卓设备、原生 CI 或完整手机协议联调。
- 公开发行审核仍为 pending。
