# MianLing v3.1.4 — Preview / 预发行

One universal Blender extension ZIP for Windows, macOS and compatible Linux builds.

## Changes / 本版更新
- 保留 3.1.3 已修复的人类牙列及 3.1.2 口腔深度修复。
- 圆润立体舌形、分级碰撞候选回退。
- 新增原始睫毛保护模式；不统一强制改成黑色。
- 保留内置面灵动画引擎、原绑定逻辑与 ARKit 表情接口。
- GitHub 统一安装包、SHA-256 校验、跨平台 CI、授权审查门槛。
- 云端 AI 请求遵守 Blender 全局在线访问设置。

## Download / 下载
Select `ai_face_prep-3.1.4.zip`, not the generated source-code ZIP.
安装包适用于声明范围内的 Blender 4.2+，无需系统 Python。Intel Mac 使用 Blender 4.x。

## Mobile mocap / 手机面捕

- Android：推荐 OpenFaceMocap v2.1.0-alpha2，优先尝试其 Live Link Face v6 模式连接面灵（UDP 21111）。此 APK 标注 MIT License，源码与许可审查完成后可随项目独立开源发布；当前为 alpha 兼容性测试候选。
- iOS / iPadOS：在 [App Store 下载 Live Link Face](https://apps.apple.com/cn/app/live-link-face/id1495370836)，选择 Live Link (ARKit) 模式（UDP 21111）。
- Stop the receiver and import the recorded OSC data to create animation keyframes. The Android app is a separate companion, not bundled into the Blender extension; the iOS app is a separate third-party application.
- 详见 [手机面捕指南 / Mobile setup](MOBILE_MOCAP.md)。

## CI validation / 原生验证状态

本附件由 GitHub Actions（`Universal extension release`）在真实官方 Blender 上构建并验证
（validate → install → enable → 注册/清理冒烟测试 → disable）：

- ✅ 通过 23/24 个目标：Windows x64（Blender 4.2/4.3/4.4/4.5.17/5.0/5.1/5.2/5.3）、
  Windows ARM64（4.5.17/5.2）、macOS Apple Silicon（4.2/4.3/4.4/4.5.17/5.1/5.2/5.3）、
  macOS Intel（4.2/4.3/4.4/4.5.17）、Linux x64（4.5.17/5.2）。
- ⚠️ macOS Apple Silicon / Blender 5.0.0：该目标被 GitHub 托管 runner 基础设施
  三次取消（任务级取消，非测试失败）；冒烟测试逻辑本身已在其余 11 个 macOS
  目标上实测通过。该单点将在后续 CI 运行中继续观察。
- 完整日志：Actions 标签 `Universal extension release`。

## Important / 重要说明
Original binding resources are excluded pending redistribution review.
完整绑定/烘焙需用户在插件偏好中指定合法取得的兼容资源目录。没有资源可先独立面部修复。
保留 GPL-3.0-or-later 和原作者/原包署名。非 Faceit 官方发行。
不建议直接在已绑定旧工程上重建几何；请先备份并测试原始模型。
