# 面灵 · MianLing 3.2.11

**AI 面部修复、自动绑定、ARKit 表情与面捕 | Universal Blender extension**

[English](README.en.md) · [安装与资源](docs/INSTALL.md) · [兼容性](docs/COMPATIBILITY.md) · [发布流程](docs/PUBLISH.md) · [版本说明](docs/RELEASE_NOTES.md)

> 预发行（Preview）：3.2.11 口腔/微笑/权重/诊断工作流。维护者 ceil-z 于 2026-12-26 审查批准 resource-free 发布（见 `RELEASE_REVIEW.json`）；公开 Release 不含原始 16 项绑定资源。新的原生 Blender CI 矩阵尚未运行，本机 Blender 5.0.0 无头验证见 `TEST_REPORT.md`。

## 功能
- AI/本地几何分析、眼球与眼睑修复、PBR 贴图生成。
- 写实真人适配：贴图眼裂/虹膜/唇线投影分析、贴图眼裂开口、眼球充满眼裂、眼睑包裹、球面眨眼、下唇权重修复。
- 口腔深度修复、圆润人类牙齿、圆润立体舌形及原始睫毛保护；多 jaw 舌走廊包络与分段弧校正、微笑折面自检与幂等下巴保护。
- 安全权重清理（仅变形骨组）、已绑定口部原地精修、`afp.diagnostics/1` 诊断报告导出；面板「诊断与维护」。
- 内置面灵独立引擎；具备合法资源后可进行面部绑定、ARKit 52 表情烘焙及面捕。
- 保留骨骼/蒙皮和旧工程保护机制；写实模型的眼部/口腔/下颌几何需从原始 GLB 副本重新执行步骤 1–4。已绑定工程可点“2. 精修已绑定眼球”应用眼球刚性校正、球面眨眼与内唇贴图修正。
- 云端 AI 请求遵守 Blender 全局在线访问设置；系统代理失效时自动尝试直连并给出中文诊断。

## 安装
1. 从 GitHub Releases（发布后）获取 `ai_face_prep-3.2.11.zip`，不是 GitHub 自动生成的 Source code ZIP。
2. Blender 4.2+ → 编辑 → 偏好设置 → 插件 → 从磁盘安装，选中 ZIP，无需解压。
3. 启用面灵，在 3D 视图按 N。只保留一份面灵启用，不需卸载原 Faceit。
4. 如需绑定/烘焙，在面灵偏好设置的「面部动画资源目录」选择合法取得的 Faceit 2.3.73 `resources` 目录。公开候选包不包含原绑定资源（16 项原资源清单见 `ASSET_INVENTORY.csv`）。

Windows、Apple Silicon Mac、Intel Mac（Blender 4.x）及适用的 ARM64 平台共用这一份安装包；无需额外安装 Python、pip、NumPy 或外部 Faceit 插件。
**这是架构无关的打包方案，不是所有 Blender 版本功能均验证通过的承诺。** 详见兼容性文档。

## 写实模型使用要点
- 从未修复的原始 GLB 副本依次执行步骤 1–4；“模型类型”保持自动识别或手动选择写实真人（修改后需重新执行第 1 步诊断）。
- 写实贴图眼的睫毛处理保持“自动”会保留原画睫毛线；需要程序化睫毛时手动选择“沿用睫毛重建”。
- 3.2.4/3.2.5 的眼睑包裹、眼区局部细分与下颌权重属于几何生成结果，已修复或已烘焙的模型需从原始 GLB 副本重新生成。
- 模拟环境与 Blender 实机行为可能存在差异，已知残留（左嘴角张嘴小尖角、左眼内眼角小楔形）见 `TEST_REPORT.md`；请用原始模型副本在 Blender 实机验收。

## 手机面部捕捉（Android / iOS）

面灵提供局域网实时面捕接收、表情动画录制与关键帧导入功能。安卓与苹果手机均可作为面捕设备，配合已经完成 ARKit 表情绑定及映射的角色使用。

| 手机系统 | 推荐应用 | 面灵接收模式 | 默认 UDP 端口 |
| --- | --- | --- | --- |
| Android | OpenFaceMocap v2.1.0-alpha2 | Live Link Face（优先测试 v6 输出） | 21111 |
| iOS / iPadOS | [Live Link Face（App Store）](https://apps.apple.com/cn/app/live-link-face/id1495370836) | Live Link Face（Live Link / ARKit 模式） | 21111 |

- 安卓：使用 OpenFaceMocap 前置摄像头面捕，选择 **Live Link Face v6**，填写 Blender 电脑的局域网 IP 与端口 `21111`。该版本为 alpha 测试版，完整协议及设备联调尚待验证。安装包内标注 MIT License；完整源码、版权与许可文件及依赖分发权待补齐，审核通过后可将其作为独立安卓开源项目及 APK 附件共同发布。当前请通过有权分发的渠道取得 APK。
- 苹果：直接从 App Store 安装 Epic Games 的免费 Live Link Face，选择 **Live Link (ARKit)**，而非 MetaHuman Animator 捕捉模式；不需要安装安卓 APK。
- 两端接入同一局域网，面灵中选择「面捕 → 实时面捕 → Live Link Face」，监听本机 IP 或 `0.0.0.0`，端口保持一致。确认实时表情有效后进行录制，停止接收器后点击「导入OSC录音」生成动画关键帧。
- 面灵按 GPL-3.0-or-later 提供源码候选；OpenFaceMocap 独立遵循其适用的许可。苹果客户端为第三方应用，不属于本项目开源范围。

详细连接、录制与开源发布说明：[手机面捕指南](docs/MOBILE_MOCAP.md)。

## 开发者
代码使用 Blender 内置 `bpy`、`bmesh`、`mathutils`、NumPy 与 Python 标准库。外部 Python 只用于构建和单元测试。
```sh
python -m pip install -r requirements-dev.txt
python scripts/run_unit_tests.py
python scripts/build_release.py
```
构建需 Python 3.11+，输出 `dist/ai_face_prep-3.2.11.zip` 与校验文件；插件 ID 保持 `ai_face_prep`。
`Source checks` 工作流测试 Python 3.11/3.13；`Universal extension release` 使用真实官方 Blender 包进行注册冒烟测试。
tag 与 manifest 不一致时拒绝构建。只有审查通过、矩阵全部通过且维护者显式批准后才创建草稿 Release，仍需手动发布。

## 授权与归属
GPL-3.0-or-later；基于 Faceit 2.3.73 的衍生作品，原作者 Fynn Braren，原 AI 修复署名 AI Modeling Studio。
详见 [LICENSE](LICENSE)、[NOTICE.md](NOTICE.md)、[ASSET_INVENTORY.csv](ASSET_INVENTORY.csv) 和 [RELEASE_REVIEW.json](RELEASE_REVIEW.json)。
资源及代码/翻译/嵌入数据来源和公开分发权尚需审查。本项目非 Faceit 官方发行。
本候选未包含个人模型、工程文件、API Key、平台专用二进制文件或 Blender 安装程序。
