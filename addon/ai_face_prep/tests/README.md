# 实机测试

在专门的测试配置与备份工程中，安装 3.1.1 和用户合法取得的原版 Faceit，先启用原版 Faceit，再运行 `blender --background --python tests/blender_smoke.py`（如需确保后台使用同一用户配置，保留其设置）。
测试脚本不会主动安装或启用 Faceit，会检查已启用的 Faceit 状态在面灵反复启用/禁用后保持不变。
再在实际图形界面使用两个不同的原始角色做 Faceit 和面灵的绑定、烘焙、控制器及面捕测试。
真实运行测试尚未执行；静态测试不能替代 Blender 验收。

## 口腔局部回归测试
`python tests/test_oral_island_cleanup.py` 可在没有 Blender 的 Python 环境运行。
实际 Blender 验收：导入原始 GLB 的副本，记录步骤 3 的清理数及唇缘/内壁；执行步骤 4，
检查 Basis 和 jawOpen 的多个强度、正常眨眼及面捕。旧版已手动修好的项目不应重新切割。

## 3.1.2 深度分类回归
`python tests/test_oral_depth_cleanup.py`（需 NumPy）验证原始参照、低位孤岛、主体与闭合组件保护、无参照保守退出和人工定位分类。实机需另行验证。

## 3.1.3 多模型参数回归
`python tests/test_model_adaptation.py`（需要 NumPy）执行 13 项纯 Python 测试。
安装后请用原始角色副本完成分步 1–4，再进行眨眼、张闭口、伸舌、微笑与面捕回归。

## 3.1.4
python tests/test_tongue_shape.py
python tests/test_tongue_fallback.py
上述测试不依赖 Blender，真实网格与动画仍需实机验收。

## 3.2.0 写实贴图人脸
`python tests/test_face_projection.py`（需 NumPy）用合成的“贴图眼睛+贴图嘴唇”平面人脸验证：重合顶点比例、多边形工具、
正面光栅化、肤色、眼裂/虹膜/睫毛线检测（眼白与虹膜必须在开口内，睫毛线留在眼睑上）、唇线与嘴角、眼球贴合、风格覆盖。
实机请用写实 GLB 原始副本执行步骤 1–4，检查眼裂边缘、眼角、眨眼、张嘴和牙舌。

## 3.2.2
`python tests/test_eye_shapes_and_network.py`：眼球形态键刚性校正与 API 失效代理自动直连。

## 3.2.3
`python tests/test_blink_and_jaw.py`：球面眨眼与 jawOpen 撕裂检测。

## 3.2.4 / 3.2.5
`tests/test_eye_shapes_and_network.py` 覆盖眼球刚性校正与失效代理直连；
`tests/test_blink_and_jaw.py` 覆盖球面眨眼与下颌撕裂检测。3.2.4 眼睑包裹/眼区细分与 3.2.5 孔洞修复、
单调下颌权重需用写实 GLB 原始副本在 Blender 中执行步骤 1–4 实机验收。
