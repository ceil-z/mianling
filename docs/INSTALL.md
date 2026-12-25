# 安装指南 / Installation

## 正确的文件
从磁盘安装的是 `ai_face_prep-3.2.11.zip`（公开包不含 `mianling/resources`；绑定/烘焙需另配合法 Faceit 2.3.73 资源目录）（根目录包含 `blender_manifest.toml` 和 `__init__.py`）。
GitHub 源码下载和 GitHub 发布总包外层 ZIP 都不能直接安装。

## Windows / macOS / Linux
- 使用 Blender 官方对应系统和 CPU 架构的版本：Windows x64/ARM64、macOS Apple Silicon 或 Intel（4.x）、Linux x64。
- Windows 与 macOS 的安装菜单相同；Mac 上也从 Blender 内部安装，不执行终端命令，不关闭 Gatekeeper。
- Blender 4.2 及以上的扩展机制。安装时选择 ZIP，不需要解压，不需要管理员权限，不需要额外安装系统 Python。
- 若安装 3.2.11 前已有面灵同 ID 旧版，请备份项目、禁用旧版、升级，必要时重启。不要重复安装多个旧版。Faceit 可保留独立安装。
- Blender 4.1/3.x 不在本扩展最低版本范围。

## 写实真人模型（3.2.0–3.2.5）
- 从未修复的原始 GLB 副本依次执行步骤 1–4；“模型类型”保持自动识别或选择写实真人（修改后需重新执行第 1 步诊断）。
- 写实贴图眼在“自动”睫毛模式下保留原画睫毛；需要程序化睫毛时手动选择“沿用睫毛重建”。
- 眼睑包裹、眼区局部细分与下颌权重属于几何生成结果；旧工程不会自动重建，请用原始 GLB 副本重新运行第 1–4 步。
- 已绑定工程可执行“2. 精修已绑定眼球”，原地应用眼球形态键刚性校正、球面眨眼与内唇贴图修正，无需重做绑定。
- 已知残留（左嘴角张嘴时小尖角、左眼内眼角小楔形）见插件包内 `TEST_REPORT.md`；沙箱与 Blender 实机行为可能有差异，请在 Blender 实机验收。

## 原版绑定资源
此公开候选 ZIP 不包含原 Faceit 2.3.73 资源。用户必须持有合法、兼容的资源才能启用完整绑定功能。
插件偏好设置 → 面部动画资源目录 → 选择 **resources 文件夹本身**。结构例如：

```text
resources/
  FaceitRig.blend
  FaceitLandmarks.blend
  FaceitControlRig.blend
  apple_shapes_reference.blend
  expressions/
    arkit_expressions.face
    new_rigify_rig/
  retarget_presets/
```

应保留原目录和文件名，不把这些资源复制进待公开的仓库。
`ASSET_INVENTORY.csv` 列出输入版本的 16 项资源文件及哈希；存在检查不等于版本或权利检查。
如无资源，面板显示缺失警告，并允许仅一键面部修复（不绑定）。选择合法资源后再使用绑定和烘焙功能。

## AI / 面捕
- 本地离线模式无需 API Key。若使用云 API，用户需配置自己的服务与密钥，并允许 Blender 在线访问。
- 面灵仅在用户主动启用云端请求时访问配置的 API；本次发布打包增加对 `bpy.app.online_access` 的检查。
- API Key 密码框不是加密保险库；不要提交 Blender 用户偏好文件、密钥、个人模型或日志。
- 实时面捕使用局域网 UDP，需配置设备 IP/端口及系统防火墙。不要暴露公网。
- 端口默认 Face Cap 19001、Live Link Face 21111、iFacialMocap 49984（沿用原版本）。同一 UDP 端口不可同时被两个插件监听。
- 可选 Rigify 功能仍需用户自行安装匹配版本的 Rigify。

## 手机面捕
- Android：OpenFaceMocap v2.1.0-alpha2 → Live Link Face v6 → 电脑局域网 IP、UDP 21111（兼容性待实测）。
- iOS / iPadOS：[App Store 下载 Live Link Face](https://apps.apple.com/cn/app/live-link-face/id1495370836) → Live Link (ARKit) → 电脑局域网 IP、UDP 21111。
- 手机和电脑在同一局域网；选择面灵 Live Link Face 接收器。实时预览成功后停止接收，点击「导入OSC录音」生成关键帧。
- 完整步骤、APK 授权状态、排错及开源发布条件见 [手机面捕指南](MOBILE_MOCAP.md)。

## 验收与故障
首次使用新副本和原始模型；先分步诊断、眼部、口部、绑定/烘焙，再测试闭眼、微笑、张闭嘴、伸舌与实时面捕。
旧工程不会自动重新生成牙舌；保持备份。发现异常记录 Blender 精确版本、OS/CPU、面板错误信息和步骤，避免提交敏感信息。
`Missing manifest`：通常选错外层源码 ZIP，请选 Release 内部真正的安装包。
`No module named bpy`：不能用系统 Python 直接运行插件入口，必须由 Blender 加载。
NumPy 导入异常：优先确认安装了对应 CPU 的官方 Blender、检查是否污染 Blender 内置 Python；不要强行替换其自带 NumPy。
