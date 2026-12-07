# Contributing / 贡献指南

在合法来源审查通过的前提下提交改动。新增功能需有回归测试，避免改坏不同模型类型和旧工程。
保留 GPL 与现有版权；不提交未核实的绑定资源、模型、贴图和密钥。
运行 `python scripts/run_unit_tests.py` 及 `python scripts/build_release.py`，
涉及 Blender API 时补充真实版本与平台测试，注明验证范围。
