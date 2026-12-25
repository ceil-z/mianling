# 兼容性与验证边界 / Compatibility

## 分发策略
- 单一 ZIP，manifest 不指定 `platforms` 或 `wheels`，不拆 Windows/macOS 版本。
- Blender 4.2.0 为最低声明版本；尚未设置未经证实的上限。
- 运行时依赖 Blender 自带 Python、NumPy、bpy、bmesh、mathutils、addon_utils、GPU 模块及 Python 标准库。
- 插件自身没有 `.dll`、`.pyd`、`.so`、`.dylib`、`.exe`、`.whl`。
- 系统 Python、pip 和虚拟环境仅用于开发；不作为普通用户安装步骤。
- Blender API 在 4.4（动画 Action slots）、5.0（API 移除）及 5.1（Python 3.13）有变化，原代码已有多处分支，但不能仅凭分支证明兼容。
- Blender 5.0 起不再提供 Intel Mac 原生版。Apple Silicon 与 Intel 不需要不同插件，只需要合适的 Blender。
- 操作系统版本、GPU 和驱动须满足对应 Blender 的官方最低要求。

| 平台 | 工作流指定的代表性 Blender 版本 | 状态 |
|---|---|---|
| Windows x64 | 4.2.0 / 4.3.0 / 4.4.0 / 4.5.17 / 5.0.0 / 5.1.0 / 5.2.0 / 5.3.0 | 未运行 |
| Windows ARM64 | 4.5.17 / 5.2.0 | 未运行 |
| macOS Apple Silicon | 4.2.0 / 4.3.0 / 4.4.0 / 4.5.17 / 5.0.0 / 5.1.0 / 5.2.0 / 5.3.0 | 未运行 |
| macOS Intel | 4.2.0 / 4.3.0 / 4.4.0 / 4.5.17 | 未运行 |
| Linux x64 | 4.5.17 / 5.2.0 | 未运行 |

这些是明确固定的测试版本，不代表各分支最新补丁，也不代表中间每个版本均已通过。首次建议用 4.5 LTS 最新适用补丁实机测试，再验证 5.2 LTS 或 5.3；4.2–5.0 采用 Blender 内置 Python 3.11 系列，5.1 起采用 3.13 系列。测试脚本将记录实际版本。 
4.1 及更早版本不支持本扩展安装；Linux ARM、其他 OS/架构和未来版本未列入矩阵。

## 已实现的自动验证
`ci.yml`：Windows/macOS/Linux 上的 Python 3.11 和 3.13 单元测试与构建（3.2.11 纯 Python 测试 108 项）。
`release.yml`：24 个固定原生 Blender 目标，从官方发布站下载测试程序并核对 SHA-256，使用独立临时用户目录，执行 manifest/ZIP 验证、从磁盘安装、插件启用/禁用两轮和注册接口检查，记录 Blender/Python/NumPy/平台。
说明：3.1.4 版本曾记录 23/24 个原生目标通过；3.2.11 已在本机 Windows x64 + Blender 5.0.0 无头完成注册冒烟、`extension validate`、纯 Python 108 项与三个真实模型（灭霸/火箭浣熊/奶龙）全流程验证（见 `TEST_REPORT.md`），但 3.2.10/3.2.11 的改动尚未在 GitHub Actions 原生矩阵中运行，上表状态仍为“未运行”。
这些任务在 GitHub Actions 实际运行后才能产生验证结果。原生矩阵下载体积较大，可能消耗 Actions 时间和费用；运行器名称、配额及可用性以 GitHub 当前账户为准。

## 仍需人工测试
- 带合法资源的真实角色绑定、烘焙、眼球/睫毛/舌头/牙齿及碰撞检查。
- 真实 Mac/Windows 图形界面、GPU、贴图、文件路径、非 ASCII 路径、局域网 OSC 设备。
- 现有工程、Faceit 共存、Rigify、ARKit 52、面捕设备与网络设置。
- Blender 5.x 的动画数据 API 与跨版本模板加载。
冒烟测试通过仅表示所测安装与注册接口可用，不代表上述功能全部通过。

## 官方参考
- https://docs.blender.org/manual/en/4.2/advanced/extensions/getting_started.html
- https://docs.blender.org/manual/en/4.2/advanced/command_line/extension_arguments.html
- https://developer.blender.org/docs/handbook/extensions/addon_dev_setup/
- https://developer.blender.org/docs/release_notes/5.1/python_api/
- https://developer.blender.org/docs/release_notes/compatibility/
- https://download.blender.org/release/
- https://docs.github.com/en/actions/reference/runners/github-hosted-runners
