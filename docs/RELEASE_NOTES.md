# MianLing v3.2.11 — Preview / 预发行

One universal Blender extension ZIP for Windows, macOS and compatible Linux builds.

## Changes / 本版更新

### 3.2.11 — 口腔/微笑/权重/诊断工作流（2026-12-26）
- **舌走廊多 jaw 包络 + 分段弧校正**：`core/tongue_corridor.py` 按 jawOpen 0.35/0.50/0.65/0.80/1.00 采样求可行 Z 区间交集；中段伸出弧拆成 `ai_tongue_arc`（低颌）与 `ai_tongue_arc_jaw`（高颌叠加）。含弧校正的舌×牙网格 jaw≥0.35 舌穿牙：灭霸 41→0、火箭浣熊 2396→646。
- **微笑折面自检 + 幂等下巴保护**：`core/smile_guard.py` 以 face_diag 折面指标检查合并微笑姿势，对折面边做位移场 Laplacian 平滑（保留最优态，重复运行不变）；下巴保护改为幅度上限，不再逐次缩小。灭霸 smile 折面 6→1、smile+jawOpen 20→17 / 32→27，7 个 face_diag 组合全部不劣于旧版。
- **新算子**：`aifaceprep.refine_bound_mouth`（已绑定模型原地精修微笑/闭嘴/吐舌，不重绑）、`aifaceprep.clean_weights_safe`（只动变形骨组，保留并校验非骨组，绑定态拒绝）、`aifaceprep.export_diagnostics`（`afp.diagnostics/1` 诊断报告，面板可设路径与一键流程后自动导出）。
- **离线 palette 泛化**：紫肤色改为颜色特征判定，不再按角色名特判。
- 面板「精修已绑定口部」在满足条件时显示；诊断报告路径默认 `//mianling_diagnostics.json`。

### 3.2.10 — 本地 fork 归入版本号（通用动物支持 + 仓库级修正）
- 3.2.6–3.2.10：`mouthClose` 精修（撕裂/未闭合口部重建）、面部骨权重清理、烘焙前骨架 REST 中性化、通用动物骨名/宽嘴/眼睑铰链轴/无齿物种识别。
- 2026-12-25：A2F 无头导入按 `exportFps` 读帧率；眼睑旋转壳联动 eyeSquint/eyeWide。
- 合并上游 v3.2.5 的 Blender 在线访问门、版本号统一与 Blender 5.x 冒烟修正。

### 3.2.0–3.2.5 — 写实真人适配（历史）
- 3.2.0：重合顶点焊接、纯 NumPy 贴图投影（眼裂/虹膜/睫毛线/唇线）、眼球贴合、模型类型选择与唇缘夹点拆分。
- 3.2.1：非流形嘴角闭合唇缘修复；3.2.2：眼球刚性形态键、内唇贴图、失效代理自动直连；3.2.3：球面眨眼、眼角折叠清理、下颌撕裂检测；3.2.4：眼球充满眼裂、眼睑包裹与眼区细分；3.2.5：眼区细分孔洞修复、眼角小孔封闭、单调解剖下颌权重。

### 保留与兼容
- 保留 3.1.4 舌形/原始睫毛保护、3.1.3 多模型牙舌策略、3.1.2 口腔深度与孤岛清理；内置面灵独立引擎、绑定逻辑与 ARKit 表情接口。
- 云端 AI 请求遵守 Blender 全局在线访问设置；失效代理自动直连并输出中文诊断。

## Download / 下载
Select `ai_face_prep-3.2.11.zip`, not the generated source-code ZIP.
安装包适用于声明范围内的 Blender 4.2+，无需系统 Python。Intel Mac 使用 Blender 4.x。
公开 Release 为 **resource-free** 包：不含原始 16 项绑定资源（`mianling/resources`），完整资源包只供原上传者本地使用。

## Mobile mocap / 手机面捕

- Android：推荐 OpenFaceMocap v2.1.0-alpha2，优先尝试其 Live Link Face v6 模式连接面灵（UDP 21111）。此 APK 标注 MIT License，源码与许可审查完成后可随项目独立开源发布；当前为 alpha 兼容性测试候选。
- iOS / iPadOS：在 [App Store 下载 Live Link Face](https://apps.apple.com/cn/app/live-link-face/id1495370836)，选择 Live Link (ARKit) 模式（UDP 21111）。
- 详见 [手机面捕指南 / Mobile setup](MOBILE_MOCAP.md)。

## CI validation / 验证状态

- 108 项纯 Python 回归测试通过：既有 90 项（口腔孤岛、深度清理、多模型适配、舌形与回退、贴图投影、眼形与网络、眨眼与下颌、通用动物 14 项、在线访问 3 项）与 3.2.11 新增 `tests/test_p2_refinements.py` 18 项（舌多 jaw 走廊、弧校正、折面平滑幂等、下巴幅度上限、权重统计/残组名、诊断报告、离线紫肤色）。
- 本机 Blender 5.0.0 无头（Windows x64）实测：`tests/blender_smoke.py` 注册/清理冒烟通过（四个新算子均已注册）；灭霸/火箭浣熊/奶龙经 `one_click_all` 全流程 OK（52 ARKit 键），`afp_smile_guard` / `afp_tongue_corridor` / `afp_tongue_arc` 报告与 `refine_bound_mouth` 幂等、`clean_weights_safe` 绑定态拒绝与解绑后非骨组保留（84 组）均通过；`extension validate` 通过。详见 `TEST_REPORT.md` 3.2.11 节。
- 已知观察：同一源模型两次烘焙的口腔内部 133 个顶点存在非确定性微差（上游口腔修复阶段）；`mouthClose` 重构分支在抽查模型上均未触发（沿用 3.2.10 行为）。
- GitHub Actions 原生 Blender 矩阵：3.1.4 曾 23/24 通过；3.2.5 与 3.2.11 的新矩阵以实际运行结果为准，本机无法运行 macOS/Linux 目标。
- 已知残留：左嘴角上方张嘴时可能有小尖角；左眼内眼角小楔形（见 `TEST_REPORT.md`）。
