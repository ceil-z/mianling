# 手机面部捕捉 / Mobile facial motion capture

适用：面灵 MianLing 3.2.11（3.2.5 起接口一致），已有 ARKit 形态键及表情映射的角色。
本指南使用现有 Live Link Face 接收器，不改变 Blender 插件源码或接收协议。

## 1. 安卓手机 / Android

推荐测试：OpenFaceMocap v2.1.0-alpha2 (`OpenFaceMocap-v2.1.0-alpha2.apk`)。

1. 从有权分发的渠道取得 APK；只安装来源可信的文件。在安卓手机上安装并授权摄像头，必要时允许局域网连接。
2. 手机与运行 Blender 的电脑连接同一局域网。
3. 打开 OpenFaceMocap，进入设置，在协议选项中优先选择 **Live Link Face v6**。
4. 「接收端 IP / 主机名」填写电脑在局域网中的实际 IP，如 `192.168.1.2`；「接收端端口」填写 `21111`。
5. 启动面灵 Live Link Face 接收器，再开始手机捕捉/数据推流。确认张嘴、微笑、眨眼能驱动角色后再正式录制。
6. 当前 APK 界面标注 52 个兼容槽位、3 个头部旋转，不含独立眼球旋转；不要将槽位数量等同于所有 ARKit 动作均具备同等追踪质量。iFacialMocap 文本 UDP 与 VMC 输出为实验功能，本指南不保证它们与面灵兼容。

本 APK 内含 MediaPipe 模型和原生运行库，显示版本为 2.1.0-alpha2，并标注 MIT License。检查仅限静态文件，尚未安装到手机运行，未验证数据包及动画映射的完整兼容性，也不是安全审计。

## 2. 苹果手机 / iOS

1. 从 [Apple App Store 下载 Live Link Face](https://apps.apple.com/cn/app/live-link-face/id1495370836)，开发者为 Epic Games。选择设备支持的 **Live Link (ARKit)** 捕捉模式，勿选 MetaHuman Animator 模式。
2. 在应用的 Live Link / Targets 设置中添加电脑局域网 IP，端口 `21111`。
3. 使用面灵的 Live Link Face 接收器；有兼容 ARKit/TrueDepth 硬件的设备优先。
4. iOS 应用独立安装，无需 APK、Unreal Engine 或外部 Faceit 插件。具体设备要求以商店及应用说明为准。

官方说明：https://dev.epicgames.com/documentation/en-us/unreal-engine/recording-face-animation-on-ios-device-in-unreal-engine

## 3. Blender 端设置（两种手机共用）

| 项目 | 设置 |
| --- | --- |
| 面灵路径 | 面捕 → 实时面捕 → Live Link Face |
| Address | 电脑本机局域网 IP 或 `0.0.0.0` |
| Port | `21111` |
| 手机发送目标 | 电脑实际局域网 IP，不是 `0.0.0.0` |
| 网络 | 同一局域网，允许 Blender 的 UDP 入站访问 |

不要把 UDP 接收端口暴露到公网，也不要让两个插件同时占用同一地址和端口。
完整面部绑定、烘焙依赖已合法取得的兼容绑定资源，见 [安装指南](INSTALL.md)。

## 4. 实时录制与动画烘焙

1. 完成角色面部绑定、ARKit 形态键生成和表情映射；在面灵面捕设置中启用所需的表情与头部动画选项。
2. 点击「启动接收器」，启动手机推流并表演。确认模型确实实时响应，而不是仅看手机网络发送状态。
3. 停止接收器，保留录制缓存，点击「导入OSC录音」，不要先清除记录数据。
4. 在导入选项中选择表情/头部动画、目标动作与起始帧等可用设置，完成关键帧导入后再保存工程。
5. 拖动时间轴或在摄影表的形态键编辑器中检查关键帧。如果只停止接收而不导入，不会自动得到可播放的动画。
6. 对已有身体骨骼动画，可按项目需要使用面灵已有头颈叠加、覆盖或仅身体头部动作模式；避免重复应用头部旋转。

## 5. 连接异常

- 手机显示已发送 UDP 不是电脑已收到的证明；检查电脑 IP、端口、网络隔离、系统防火墙及接收器是否启动。
- 手机与电脑不要分别连到互相隔离的访客网络。
- 若仅安卓无法驱动角色，先使用 iOS ARKit 或已验证的发送端排除角色绑定问题，再记录安卓实际 UDP 数据格式和面灵解析日志。
- 如果停止接收后时间轴无动作，先检查是否已成功导入 OSC 录音及目标形态键是否有关键帧。

## 6. 开源与发布 / Licensing and distribution

面灵 Blender 插件源码候选：GPL-3.0-or-later，保留 Faceit 原作者和 AI Face Prep 的署名。
OpenFaceMocap 是独立安卓客户端，所提供 APK 中标注 MIT License。该标注不等于已经取得完整源代码或所有依赖的再分发许可。当前未获得对应安卓源码、完整 MIT 版权通知及完整依赖/模型授权记录，也没有核实到对应公开源代码仓库。
当前 GitHub 发布候选仅公开准备面灵源码与使用指南；安卓 APK 及其校验记录保存在交付总包的本地专用区域，不在 GitHub 仓库、公开 Release 或 Blender 扩展 ZIP 中。

维护者如需一起公开发布两个开源项目，请补齐对应 Android Studio/Gradle 源码、构建说明、版权与完整 MIT 许可证、第三方依赖和模型许可证，并确认 APK 和源码的公开分发权；完成协议联调后，在 GitHub 使用独立子项目或独立仓库发布 Android 源码，并将 APK 作为单独的 Release 附件。不要给安卓项目套用面灵的 GPL，也不要把仅有 APK 的情况描述为已完整开源。

Live Link Face 是 Epic Games 的第三方应用，免费商店下载不代表开源。本项目仅提供兼容连接说明和官方下载链接，不再分发该应用。

原面灵资源、代码与翻译的审查门槛仍然有效，见 [发布流程](PUBLISH.md) 和 [版权说明](../NOTICE.md)。
