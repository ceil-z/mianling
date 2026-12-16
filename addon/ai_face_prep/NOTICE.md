# 版权与来源 / Copyright and provenance

面灵 · AI Face Prep 3.1.1，2026-12-06，口腔精修测试候选版。
Faceit 2.3.73: Copyright (C) 2020 Fynn Braren.
原项目文档：https://faceit-doc.readthedocs.io/en/latest/
AI Face Prep 输入包原署名：AI Modeling Studio。
本项目是基于用户提供的 Faceit 2.3.73 中文版及面灵 2.3.74/AI Face Prep 3.0.0 的 GPL 衍生作品，
并非独立从零重写、非原作者官方发行或背书。保留原始程序文件适用版权及 auto_load.py 原署名。
本次修改包含独立运行时命名空间、模板载入、旧角色保护和面捕端口，日期 2026-12-06，见 CHANGELOG.md。
集成程序按 GPL-3.0-or-later 提供，完整许可证见 LICENSE。
原 `.blend`、`.face` 和 `.json` 资源的逐项公开分发权及原中文翻译来源未核实；
`ASSET_INVENTORY.csv` 列出 16 个原资源，完整包只供原上传者本地测试。
无资源源码候选包不含这些文件，但仍需确认代码、翻译和嵌入第三方数据授权，
并履行 GPL 对对应源码及相关通知的要求。不要公开分发缺少授权的内容。
Faceit、ARKit、Audio2Face、Live Link Face 等标识分别属于其权利人，仅说明来源/兼容性。
本说明不是法律意见，亦不额外限制依法获得的 GPL 权利。

3.1.1 新增局部口腔孤岛分类、BMesh 重建前后复检与回归测试；修改日期 2026-12-06。

3.1.2（2026-12-06）：新增原始面部深度参照、三处局部检查及仅选择的人工复检入口。GPL 和原署名不变。用户提供的测试 GLB 未随包分发。

3.1.3：在用户提供的 3.1.2 基线上修改牙舌特征与睫毛纹理保护；保留原许可、原署名、资源清单及未核实的资源授权状态。仅本地测试候选，不代表获准公开再分发。

3.1.4：基于3.1.3增加舌形候选和原始睫毛保护。保留原许可及资源清单，未核实的资源再分发权利仍需核实。

3.2.0：在 3.1.4 基础上新增写实真人适配（贴图投影检测、贴图眼裂开口、焊接判定、唇缘夹点拆分）。保留原许可、原署名与资源清单；资源再分发权利仍需核实。

3.2.1：修复写实模型闭合唇缘在非流形嘴角处断开，改为手动拆分顶点面扇并附诊断信息；保留原许可、署名与资源清单。
3.2.2：新增眼球形态键刚性校正、内唇贴图修正与失效系统代理自动直连，网络错误给出中文诊断；保留 Blender 全局在线访问设置检查。GPL 和原署名不变。
3.2.3：新增写实贴图眼球面眨眼、眼角折叠清理与泪阜网面、下颌撕裂检测及实测下颌旋转回退。保留原许可、原署名与资源清单。
3.2.4：眼球尺寸充满眼裂、眼睑包裹眼球、眼区局部细分与眼窝封底。保留原许可、原署名与资源清单。
3.2.5：修复眼区细分孔洞、封闭眼角折叠清理后的小孔、改为单调下颌权重避免下唇翻折。保留原许可、原署名与资源清单。

GitHub 发布候选：不包含原始 16 项绑定资源；源代码/翻译及嵌入数据的公开发布权仍需维护者确认。
This candidate excludes the original 16 binding resources. Public distribution of the code, translation and embedded data remains subject to provenance review. No public release has been authorized by this packaging step.

## 手机面捕配套应用 / Mobile companion applications
OpenFaceMocap v2.1.0-alpha2 的所提供 APK 内标注 MIT License，包名 `com.openfacemocap.app`。
其完整对应源码、版权通知、完整许可及第三方依赖/模型授权尚未提供或核实。
它是独立安卓应用，不属于面灵 GPL 衍生代码；未包含在候选公开仓库及 Blender 安装 ZIP 的二进制文件中。
仅交付总包的本地专用目录保留原始 APK，以便原上传者在有权使用的前提下测试。
须补齐并确认源码、许可及再分发权后，方可独立公开发布其源码和 APK。
Live Link Face 归 Epic Games，用户从 Apple App Store 自行下载安装；本项目不重新分发该应用。
文档对两款应用的提及仅为使用及协议兼容性说明，不代表官方背书或安卓实机联调通过。
