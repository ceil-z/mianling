# MianLing v3.2.5 — Preview / 预发行

One universal Blender extension ZIP for Windows, macOS and compatible Linux builds.

## Changes / 本版更新

### 3.2.5 — 面部孔洞与下唇翻折修复
- 修复 3.2.4 眼区局部细分产生的零面积碎片与面部开口（眉头、鼻梁侧、外眼角），改为保持绕向的 1/2/3 边细分模式。
- 眼角折叠清理后的小孔在眼睑皮肤深度带内以三角扇封闭（中心点、平均 UV）。
- 下颌权重改为单调解剖分布（唇线以下平滑升到下巴 100%，嘴角渐变），张嘴时下唇不再翻折。

### 3.2.0–3.2.4 — 写实真人适配
- 3.2.0：重合顶点比例焊接（适配 glTF UV 接缝拆分）；新增纯 NumPy 正面贴图投影（`core/face_projection.py`）：肤色、贴图眼裂/虹膜/睫毛线、贴图唇线与嘴角、眼球贴合；“模型类型”选择（自动/写实真人/卡通风格）；贴图眼裂开口、写实眼球比例与唇缘夹点拆分。
- 3.2.1：修复写实模型闭合唇缘在非流形嘴角处断开（手动拆分顶点面扇并附诊断信息）。
- 3.2.2：眼球形态键改为绕眼球球心的刚性旋转；内唇面改用唇色贴图坐标；系统代理失效（WinError 10061）时自动直连并给出中文网络诊断。
- 3.2.3：写实贴图眼球面眨眼（`core/eyelid_blink.py`）；眼角折叠清理与浅“泪阜”网面；下颌撕裂检测与实测下颌旋转回退。
- 3.2.4：眼球直径约 0.96 倍眼裂宽度；眼睑沿视线包裹眼球、眼区局部细分与眼窝三角扇封底。

### 保留与兼容
- 保留 3.1.4 舌形/原始睫毛保护、3.1.3 多模型牙舌策略、3.1.2 口腔深度与孤岛清理；内置面灵独立引擎、原绑定逻辑与 ARKit 表情接口不变。
- 云端 AI 请求遵守 Blender 全局在线访问设置；失效系统代理自动直连并输出中文诊断。
- 需从原始 GLB 副本重新执行步骤 1–4 以获得 3.2.4/3.2.5 的眼睑与下颌几何；已绑定工程可用“2. 精修已绑定眼球”原地应用 3.2.2/3.2.3 修正。

## Download / 下载
Select `ai_face_prep-3.2.5.zip`, not the generated source-code ZIP.
安装包适用于声明范围内的 Blender 4.2+，无需系统 Python。Intel Mac 使用 Blender 4.x。

## Mobile mocap / 手机面捕

- Android：推荐 OpenFaceMocap v2.1.0-alpha2，优先尝试其 Live Link Face v6 模式连接面灵（UDP 21111）。此 APK 标注 MIT License，源码与许可审查完成后可随项目独立开源发布；当前为 alpha 兼容性测试候选。
- iOS / iPadOS：在 [App Store 下载 Live Link Face](https://apps.apple.com/cn/app/live-link-face/id1495370836)，选择 Live Link (ARKit) 模式（UDP 21111）。
- Stop the receiver and import the recorded OSC data to create animation keyframes. The Android app is a separate companion, not bundled into the Blender extension; the iOS app is a separate third-party application.
- 详见 [手机面捕指南 / Mobile setup](MOBILE_MOCAP.md)。

## CI validation / 验证状态

- 76 项纯 Python 回归测试已在本机构建时全部通过：插件内 73 项（口腔孤岛 12、深度 9、多模型 13、舌形 15、舌形回退 3、贴图投影 8、眼形与网络 6、眨眼与下颌 7）与仓库额外 3 项 Blender 在线访问权限测试。
- 3.2.4/3.2.5 的眼睑包裹、细分、下颌权重与孔洞修复已在模拟 bpy/bmesh 环境和原始写实 GLB 对照中验证；尚未在 Blender 实机执行完整绑定/烘焙/面捕。
- 上一版 3.1.4 的 GitHub Actions 记录为 23/24 个原生目标通过（macOS Apple Silicon / Blender 5.0.0 被 runner 基础设施取消）；3.2.5 的新一轮原生矩阵尚未运行。
- 已知残留：左嘴角上方张嘴时有小尖角；左眼内眼角小楔形（见 `TEST_REPORT.md`）。

## Important / 重要说明
Original binding resources are excluded pending redistribution review.
完整绑定/烘焙需用户在插件偏好中指定合法取得的兼容资源目录。没有资源可先独立面部修复。
保留 GPL-3.0-or-later 和原作者/原包署名。非 Faceit 官方发行。
不建议直接在已绑定旧工程上重建几何；请先备份并测试原始模型。
