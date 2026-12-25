# 3.2.11 — 口腔/微笑/权重/诊断工作流（2026-12-26）

> 2026-12-25 调研清单（`docs/面灵插件维护与升级.md` §2）的 P2 落地：无渲染、Offline 规划可复现。
> 版本号统一升至 3.2.11；纯 Python 测试 108 项通过（新增 18 项）。

## 口腔：舌走廊多 jaw 包络 + 分段弧校正（`core/tongue_corridor.py` + `_refine_tongue_out_shapekey`）
- 3.2.10 的舌走廊只在 jawOpen≈0.65 单点求解，换 jaw 后舌头穿牙。现按 `JAW_SAMPLES = (0.35, 0.50,
  0.65, 0.80, 1.00)` 采样：`LinearTongueCorridor` 复刻原走廊几何（牙/唇下上界），
  `solve_multi_jaw_to_dz()` 对每个舌顶点求各 jaw 的可行 Z 区间交集并取最小修正，根部（over_w≤0.25）
  保持原路径；结果写入 `main_mesh["afp_tongue_corridor"]`（samples / conflicts / infeasible / trimmed /
  max_trim_mm / w_ref）。
- 中段伸出弧校正拆成两把键：`ai_tongue_arc`（权重 `4t(1-t)`）+ `ai_tongue_arc_jaw`（权重
  `4t(1-t)·ramp(jawOpen)`，jaw≤0.5 为 0、jaw≥1 为 1）。先解低 jaw 对（0.35–0.50，受上牙/上唇
  天花板约束），再在高 jaw 对（0.65–1.00）上叠加抬升；每把键用逐对区间交集求解、邻居平滑、
  有界回滚，结果写入 `main_mesh["afp_tongue_arc"]`。两键在 tongueOut=0/1 处都为 0。
- 含弧校正的实测（tongue×jawOpen 抽查网格，舌×牙对数合计，jaw≥0.35 且 tongue≥0.5）：
  灭霸 41 → **0**（jaw≥0.35 全 0）；火箭浣熊 2396 → **646**（jaw≥0.65 仅残留少量下牙/口腔黏膜基线，
  tongueOut=1.0 时 110 → 58；旧版 jaw=1.0/tongue=0.5 为 242 对下牙）。

## 微笑：折面自检（Laplacian 平滑）+ 幂等下巴保护（`core/smile_guard.py` + `_refine_mouth_smile_shapekeys`）
- `FoldMetric` 复刻 face_diag 折面指标（相邻面法线 >100° 且较静止增量 >45° 记为 fold_new）；
  `damp_new_folds()` 对折面边两端点及其一邻域做位移场 Laplacian 平滑（默认 lam=0.7 / lam_nbr=0.3），
  保留折面数最少的状态，无法改进时原样返回（重复运行幂等）。
- 下巴保护改为 `cap_chin_delta()`：以上方参考位移 `d_ref` 与平滑 keep(z) 作为**幅度上限**，
  重复运行不再逐次缩小（3.2.10 是每运行一次乘一次 keep）。
- 结果写入 `main_mesh["afp_smile_guard"]`（sides z/x_scale、chin_capped、guard fold_new before→after、
  damped_verts、safe_slider_max=1.2）。实测灭霸 smile 折面 6→1、smile+jawOpen 20→17 / 32→27
  （7 个 face_diag 组合全部不劣于 3.2.10）；火箭/奶龙 无需平滑（折面 0 / 平滑无改进→不变）。

## 安全权重清理算子 `aifaceprep.clean_weights_safe`（`core/weight_safety.py`）
- 仅动**变形骨组**（`group_select_mode='BONE_DEFORM'`）：clean(0.01, keep_single) → limit_total(4)
  → normalize_all；真实选中并激活对象（后台 `temp_override` 对 clean/limit_total 无效）。
- 绑定态拒绝执行（面灵 `DEF-*`/`mianling*` 非骨组会被 BONE_DEFORM 误当变形组清理）；可选
  `purge_mianling_groups=True` 只清 `DEF-`/`DEF_`/`mianling*` 且跳过锁权重组，保留其余非骨组
  并用 sha256 校验清理前后非骨组权重不变。报告写入 `mesh_obj["afp_weight_clean_safe"]`。
- 实测（模拟解除绑定后）：灭霸变形组 52、权重修改 2901、最大影响 8→4、verts_over_4 6→0、
  84 个非骨组保留；火箭 51 组、修改 3426、最大影响 9→4、84 组保留；purge 后 84→0。
- `mianling/core/vgroup_utils.cleanup_vertex_groups()` 增加 `limit/keep_single/group_select_mode`
  参数；`mianling/rigging/rig_join_to_body.py` 末尾清理改为 `BONE_DEFORM`。

## 精修已绑定口部 `aifaceprep.refine_bound_mouth`（`refine_bound_mouth()`）
- 不重绑、不重切，直接对已烘焙模型重跑微笑防折 / mouthClose / 舌走廊三项并更新 `afp_mouth_refine`
  与状态栏摘要；要求 `afp_mouth_repaired` 且 analysis 与主网格一致。实测灭霸 0.3–0.4s、火箭 0.2s，
  重复运行仅 float32 舍入级变化（≤1.2e-7 m）。

## 诊断报告 `aifaceprep.export_diagnostics`（`core/diagnostics.py`）
- 新算子导出 `afp.diagnostics/1` JSON：插件版本（读 `blender_manifest.toml`，扩展加载时无 bl_info）、
  场景/主网格 `afp_*` 属性、形态键、修改器、顶点组、骨架与面捕约束、AI_Eye/Eyelid/Teeth/Tongue
  分件形态键与全部驱动（表达式+变量）；路径支持 `//` 相对 blend。
- 面板「诊断与维护」新增报告路径、一键流程后自动导出开关；`OneClickAll` 成功后可选导出并把路径
  追加到状态消息（默认关闭）。

## 离线 palette 泛化（`core/ai_planner.py`）
- 角色名特判 `is_purple_titan` 改为颜色特征 `is_purple_skin`（红蓝均显著高于绿，或 prompt 含紫肤色
  描述词），不再依赖 thanos/灭霸/titan 字样；示例文本同步泛化。紫肤色分支仍适配冰蓝虹膜/象牙牙釉质/
  梅紫黏膜。

## 版本与测试
- `blender_manifest.toml` / `__init__.py` bl_info / `eyelid_blink.REVISION` / `feature_controls.REVISION` /
  `plan_context.SCHEMA` / `mianling/panels/ui.py` / `ui/panel.py` 全部统一 3.2.11。
- 新增 `tests/test_p2_refinements.py`（18 项，可直接 `python` 或 pytest）：舌多 jaw 走廊与弧/折面度量与
  平滑幂等/下巴上限/权重统计与残组名/诊断报告与版本读取/离线紫肤色判定。全部 108 项通过。
- `tests/blender_smoke.py`：版本 3.2.11，并检查 `one_click_all / refine_bound_mouth / clean_weights_safe /
  export_diagnostics` 四个算子均已注册。

# 3.2.10 — 本地 fork 转正（通用动物支持 + 仓库级修正）

> 本地 fork 维护归档版：以上游 ceil-z/mianling v3.2.5（2026-12-16）为基线，合并 2026-12-13～15 的本地
> fork 修复（原代码内 REVISION 已到 3.2.10，但 manifest / bl_info / 面板此前仍停留在 3.2.5 或 3.1.4）。
> 版本号现统一为 3.2.10；完整维护说明见 `dev/notes/面灵插件维护与升级.md`。

## 修复（2026-12-25）
- A2F 无头导入帧率：`MIANLING_OT_ImportA2FMocap._prepare_import_metadata()` 从 JSON 读取 `exportFps`
  与 `numPoses`（52→ARKIT / 46→A2F，缺 `numPoses` 时按 `weightMat` 列数推断），在 `invoke()` 与
  `execute()` 两条路径都会调用。此前仅 `invoke()` 读取，`EXEC_DEFAULT` 无头调用被固定为 60 行/秒。
  依赖旧行为的 `projects/mianling-intro/scripts/assemble_host.py` 已同步删除 `record_frame_rate=30.0`。
- 眼睑旋转壳联动：`AI_Eyelid_L/R` 的 blink 旋转 driver 除 `eyeBlinkLeft/Right` 外新增
  `eyeSquint*`（`+0.62`）与 `eyeWide*`（`-0.35`）变量：
  `base + span * clamp(max(v, 0.62 * s - 0.35 * w))`，微笑/眯眼/睁大时眼睑与睫毛同步运动，
  纯眨眼（v=1）仍完全闭合。`_add_shapekey_simple_driver()` 新增可选 `extra_vars` 参数；
  已有模型由 `projects/mianling-intro/scripts/eye_fix.py` 重写（已改为从现有 driver 解析 base/span，
  不再硬编码 3.2.5 角度常量）。

## 本地 fork 既有修复（3.2.6–3.2.10，本次正式归入版本号）
- 口部与口腔：新增 `_refine_mouth_close_shapekey`（`core/mianling_bridge.py`）：在 open-mouth / 鸟喙等
  被 Faceit 撕裂或过度拉伸的网格上重建 `mouthClose`（企鹅翻面 12→6、最大拉伸 13.77×→4.11×）。
- 面部权重保护：新增 `_sanitize_face_bone_weights`（`core/mianling_bridge.py`）：限制眉/面部骨权重向
  非面部区域外溢（Meshy 后脑位移 13.6 mm→0.000 mm）；烘焙前将身体骨架 REST 中性化，避免非中性姿态
  污染 ARKit 形态键。
- 通用动物 / 非人形支持（3.2.9）：新增 `core/generic_face_rules.py`——`.l/.r`、`_L/_R`、`Left/Right`
  等骨名左右识别；宽嘴口裂与 BVH 可见性适配（`core/mouth_repair.py`）；眼睑铰链轴按视线/面部朝向
  选择（`core/eye_repair.py`）；无齿物种自动识别（`detect_toothless_species`，离线与在线规划均接入，
  用户显式提牙/尖牙时优先）。
- 眼睑：`eyelid_blink` / `feature_controls` 的 `REVISION` 升至 3.2.10；眼睑旋转驱动角度按模型分析值
  生成（3.2.9 起）。
- 回归测试：新增 `tests/test_generic_animal_support.py`（14 项）；`test_blink_and_jaw.py` 补齐 3.2.8
  回归项；fork 纯 Python 测试共 90 项通过（原安装版 85 + blink 回归 2 + 网络权限 3）。

## 合并自上游仓库（v3.2.5 main）
- `core/ai_planner.py`：新增 `_blender_online_allowed()`，在云端规划请求与 `test_api_connection` 前
  检查 `bpy.app.online_access`，Blender 禁止在线访问时直接回退本地方案（保留本地无齿物种提示逻辑）。
- 新增 `tests/test_release_network.py`（3 项，无网络调用）。
- `tests/blender_smoke.py`：版本断言更新为 3.2.10；`preferences.bl_idname` 检查改为
  `type(preferences).bl_idname`（兼容 Blender 5.x）。

## 版本卫生
- `blender_manifest.toml`、`__init__.py` bl_info、`core/plan_context.py` SCHEMA、`mianling/panels/ui.py`
  与 `ui/panel.py` 版本标签统一为 3.2.10。
- `tests/test_generic_animal_support.py` 的 `unittest.main()` 移到文件末尾（此前放在文件中部，
  pytest 收集不到后 3 项；直接 `python` 运行也会提前退出）。

# 3.2.5 — 面部孔洞与下唇翻折修复

- 修复 3.2.4 新增的面部孔洞：眼区局部细分对“两条边被细分”的相邻三角形生成了零面积碎片，旧边残留成开口
  （眉头、鼻梁侧、外眼角）。改为显式、保持绕向的 1/2/3 边细分模式；沙箱复查细分本身不再新增任何开口或非流形边。
- 眼角折叠清理后残留的小孔：在眼睑皮肤深度带内，除主眼裂外的小闭环用三角扇封闭（中心点、平均 UV）。
- 下唇翻折：插件实测下颌权重在下唇上不一致（唇线 100%，唇体 25–50%），张嘴时唇线从唇体下方穿过、58 个三角面翻转。
  新的下颌权重：唇线以下从唇线权重平滑升到下巴 100%，嘴角处与唇线同样渐变，嘴角外侧沿嘴角→下颌角斜线过渡，
  嘴角附近唇线与唇体一起松弛。沙箱中外露皮肤翻面由 9 处降到 6 处（集中在左嘴角），下唇整体平滑。
- 全部 71 项纯 Python 测试通过。

# 3.2.4 — 眼球充满眼裂、眼睑包裹眼球

- 眼球尺寸：直径约为贴图眼裂宽度的 0.96 倍（原 0.78–0.9 倍），眼白可以延伸到内外眼角；
  角膜顶点放在原贴图眼睛表面的深度；左右眼在分析阶段先对称，确保后续包裹与最终眼球一致。
- 眼睑包裹（wrap）：AI 模型眼部很平，睑缘悬在眼球前方形成缝隙。现在睑缘沿视线方向贴到眼球表面（+2%），
  超出眼球轮廓的眼角收到赤道前方；周围眼睑皮肤以平滑衰减跟随，并做仅限深度方向的松弛（不移动贴图）；
  任何留在眼球内的皮肤会被抬出。
- 眼区局部细分：眼部三角面 1→4 细分（UV 插值、骨骼权重平均），开口边缘、包裹和眨眼都更平滑。
- 眼窝封底改为深处的三角扇（原非平面 n 边形可能向前穿出，在眼角形成深色五边形）。
- 不再对写实贴图眼执行“眼球前凸后移”，避免与包裹后的眼睑错位。

# 3.2.3 — 眨眼、眼角与下唇撕裂修复

- 球面眨眼（新模块 `core/eyelid_blink.py`）：写实贴图眼的 eyeBlinkLeft/Right 改为眼睑绕眼球球心旋转。
  上睑缘移到闭合线（眼裂高度约 25%），下睑缘上抬相接并略有重叠；画在睑缘上的睫毛带整体移动，不再被拉长；
  眼角附近改为竖直闭合；眼睑始终保持在角膜外侧；同步重建 ai_blink_arc 半程校正键，半闭时眼睑不切入眼球。
  Faceit 在眼睑区以外的眨眼联动平滑保留。
- 眼角折叠清理：删除眼裂附近的非流形折叠面（只保留最连续的一对面）和朝后的碎片，仅限眼睑皮肤深度带，
  不会误删垂在眼前的头发。
- 眼角网膜：眼裂超出眼球轮廓的内外眼角，眼窝内衬改为朝眼球方向的浅“泪阜”网面，遮住眼球侧面。
- 下颌：新增 `deformation_damage` 撕裂检测（翻面三角形、极端拉伸）。Faceit 骨骼热权重的 jawOpen
  若撕裂下唇，或模型属于“闭合唇+内腔”融合唇，改用插件实测下颌旋转（沙箱中张嘴下唇完整）。
- 已绑定工程：点“2. 精修已绑定眼球”即在原地执行球面眨眼重建与 jawOpen 检查，不重新绑定。
- 新增测试 `tests/test_blink_and_jaw.py` 5 项；全部 71 项通过。

# 3.2.2 — 眼球刚性、内唇贴图与网络修复

- 眼球形态键刚性校正（新模块 `core/eye_shapes.py`，纯 NumPy）：烘焙后把 AI_Eye_L/R 的每个形态键重建为
  “绕眼球球心旋转”。本侧 eyeLookUp/Down/In/Out 保留合理的烘焙角度（3–50°、方向正确、无变形）并去除平移，
  否则使用默认角度（上 22°、下 25°、内/外 28°）；其余形态键（另一只眼的视线、眨眼、眯眼、睁大、皱眉、张嘴等）
  一律不移动眼球。修复演示动作中眼球飞出眼眶、张嘴时眼球前凸的问题。
- 已绑定烘焙的工程：再点一次“2. 精修已绑定眼球”即可原地执行上述校正和内唇贴图修正，不改网格拓扑、不重新绑定。
- 内唇贴图修正（`clean_inner_lip_uvs`）：张嘴后可见的内唇面若采样到原贴图中画的白色牙齿或黑色缝隙，
  改用外唇最红的唇色坐标，消除张嘴时唇内白色/黑色锯齿片。仅修改 UV，可用于已烘焙模型。
- AI 接口网络：Windows 系统代理已设置但代理软件未运行时（WinError 10061“目标计算机积极拒绝”），自动改用直连重试；
  错误信息改为中文诊断（代理失效、防火墙、超时、证书、域名、401 Key 无效、402 余额不足、429 限流等）。
- 测试：新增 `tests/test_eye_shapes_and_network.py`（6 项，含本地模拟失效代理）；全部 66 项通过。

# 3.2.1 — 闭合唇缘修复

- 修复 Blender 实机报错“口部修复阶段【验证上下唇边界】失败：未找到可靠的闭合唇缘”。
  原因：写实模型闭合嘴唇的嘴角处有 3–4 个面共用的非流形边；Blender 的 `bmesh.utils.vert_separate`
  不会拆开经由非流形边相连的面扇，清理口腔内腔后唇缘在嘴角断开。
- 改为用基础 BMesh 操作手动拆分顶点（`_rip_vertex_fans`）：跨非流形边只保留绕向一致、最连续的一对面，
  其余折叠面单独拆出，嘴角唇面不会被拆成孤岛后误删（不再出现嘴角破洞）。
- 唇缘仍无法闭合时，错误信息附带诊断数据（内腔清理面数、拆分夹点数、嘴部开放边数、候选唇缘点/边数）。
- 一键流程：眼部完成后立即保存诊断与方案；若口部中止，提示“眼部已完成并保留”，可直接单独执行第 3 步。

# 3.2.0 — 写实真人适配版

- 焊接判定：新增重合顶点比例（`coincident_vertex_ratio`），UV 接缝拆分的 glTF 写实模型自动焊接（实测 20247→13325 顶点）。
- 新模块 `core/face_projection.py`（纯 NumPy）：皮肤主体正面光栅化（贴图+深度）、肤色众数估计、贴图眼睛检测（眼白/虹膜/睫毛线，
  高光剔除、凸包平滑眼睑曲线、虹膜圆约束）、贴图唇线检测、眼球贴合拟合、无 SciPy 连通域与多边形工具。
- 分析器：眼球岛球形度/深度检查；有可信贴图眼时，过滤与贴图眼位置不符的眼球岛、开口环和背面环；新增 `painted_sealed` 眼模式、
  `style_class`、`painted_features` 报告字段；贴图唇线用于嘴角与唇缝；“舌头残片”需位于皮肤表面之后；肤色与虹膜色取自投影。
- 眼部修复：新增 `_carve_painted_eye_aperture`（按贴图轮廓删除面、移除毛刺、边缘吸附轮廓、两环眼窝内衬+封底）和
  `_clean_painted_rim_uvs`（去除边缘残留眼白，内衬统一使用眼睑粉色贴图坐标）；写实贴图眼在“自动”睫毛模式下保留原画睫毛。
- 眼球：半径为眼裂宽度 0.45 倍（同时覆盖眼裂高度），按睑缘拟合深度，并检查周围皮肤不被穿出（必要时缩小或后移）。
- 光学：写实贴图眼保持实测虹膜，不做 16–21% 放大；其他写实模型放大上限 6%。
- 口部修复：新增 `_separate_pinched_lip_verts`，清理闭合口腔内腔后拆开上下唇共享顶点，避免唇缘形成多个夹点小环而中止。
- 界面：新增“模型类型”（自动/写实真人/卡通风格），诊断区显示风格与贴图特征使用情况。
- 测试：新增 `tests/test_face_projection.py`（8 项，合成贴图人脸）；原 52 项回归全部通过。面捕模块未改动。

# 3.1.4 — 舌形精修与原始睫毛保护版

- 舌头新增连续椭圆圆顶候选：舌尖宽高同步收圆，前段饱满，根部平滑锁定，细长舌体按比例适当缩短。
- 保留现有 BMesh 拓扑、原来的加厚方案、碰撞强度分级与回退；新增候选失败可回退至 3.1.3 加厚方案。
- 新增睫毛处理枚举：自动、保留原始睫毛、沿用睫毛重建；实际选择记录在目标网格及分析数据。
- 保留模式不执行睫毛专门删除、重建、眼睑 UV 修复；仍执行常规眼球修复和已有眼睑表情流程。
- 保留 3.1.3 牙冠、獠牙、口腔深度清理、无牙无舌模式及独立绑定资源；不自动升级旧工程几何。
- Blender 实机尚未验证。

# 3.1.3 — 多模型自适应精修候选版

- 完整 Blender 4.2+ 本地安装包，保持扩展 ID `ai_face_prep`。
- 人类牙齿描述明确覆盖 AI 的獠牙推断；卡通人类圆钝犬齿，保留长吻部的牙弓空间约束；未指定人类或圆润牙齿时保持原有造型路径。
- 稍厚舌头目标系数 1.30，较厚目标 1.42；加厚偏向舌背，减少口腔底部外扩。保留原有碰撞候选试验及回退。
- 新生成睫毛使用深色且独立的材质；替代睫毛生成成功后才允许原色带清理。仅在确认的简单不透明材质上进行局部 UV 清理，保护与其他面重叠的 UV 像素，并使用贴图/材质副本。
- 保留 3.1.2 口腔深度清理模块、原绑定资源和独立引擎。其他模型完整实机回归尚未完成。
- 不自动重建已生成的口腔或形态键；测试请从原模型副本开始。

# 3.1.2 — 2026-12-06 口腔深度判定与残片定位候选版

针对 3.1.1 仍有下唇孤立面残留的问题。使用用户重新提供的原始 GLB
进行位置合并后的网格连通性、真实口部边界及正面投影深度分析。
原始网格中存在一块独立的 39 顶点 / 48 三角面开放片，
测得其全部 39 个顶点在主体头部网格的正面投影最前交点之后；
该片低于原始 28 顶点口部边界的最低点约 11.2 mm（模型原始换算坐标）。
旧 3.1.1 的窄区域分类器在本次测量参数范围内未选中该片。
这不证明修复后截图中的残片一定来自同一片，也不能替代 Blender 实机测试。

- 新增 `core/oral_depth_cleanup.py`：在修改原始口腔前建立面部主体深度参照，
  使用实际唇缘或经过局部主体支持的诊断估计，判断独立开放网格是否位于原面部包络后方。
- 切割前先完整移除深度证据充分的孤岛；旧口腔切割后、口腔重建后复用原始参照复检。
- 保持现有窄范围分类器作为补充。保护主体、唇缘连接的连续内腔、绑定偏移顶点、
  闭合组件和可识别的几何接缝。证据不足时保留，不进行全局删除。
- 新增“定位可疑口腔孤岛（仅选中）”按钮，供检查已修复/烘焙的主网格。
  只改变选择状态并进入编辑模式，不自动删除、不改坐标、不重做绑定。
  老版本工程需要有效唇缘属性与对应诊断记录；缺少记录时提示用户。
- 状态栏显示切割前删除的面数，便于判断新增清理是否执行。
- 不改变独立动画引擎、牙舌生成核心、下颌实测或绑定流程。
- 包内测试 21/21；实际 GLB 的原始连通网格分类及人工构造的局部残片测试 24/24。
  尚未在 Blender 内运行 BMesh 切割、绑定、烘焙或实际界面按钮。


# 3.1.1 — 2026-12-06 口腔残留孤岛清理候选版

针对用户反馈：人物主网格在下唇内侧残留孤立面片，手动删除后恢复正常。
这不证明残片一定由哪一步产生；新版覆盖旧口腔残留及切割后形成的局部碎片。

- 保留 3.1.0 的 Faceit 共存模式和内置面灵引擎。
- 在两种旧口腔处理路径共同通过真实唇缘验证后、生成新内壁之前，检查并清理口腔局部孤岛。
- 在生成连续内壁之后、提交 BMesh 和记录逐顶点下颌数据之前，再复检一次。
- 只自动选择完全位于实测嘴部安全区域的开放式独立小网格（3–128 顶点、1–192 面），不全局清扫模型。
- 保留主体网格、与唇缘/权重偏移连接的组件、闭合孤岛及与保护区域边界几何重合的接缝。首轮保留的接缝也保护到第二轮。
- 状态栏增加「口腔孤岛清理：N片/M面」，主网格自定义属性 `afp_oral_island_cleanup` 保存统计。
- 原口腔洪泛切割、内壁生成、牙舌形状、下颌实测、绑定与表情模块保持原实现；本次增加的清理适用于未修复的原始网格。
- 不改变已绑定工程，不提供已烘焙网格的自动拓扑修改。旧工程已经手动修好的不需要再切割。
- 分类算法合成网格回归测试已通过，尚未在真实 Blender 或用户 GLB 上执行完整修复、烘焙与视觉对照。

# 3.1.0 — 2026-12-06 独立引擎共存候选版

- 面灵仅使用内置 GPL 引擎，不检测或切换到外部 Faceit，也不自动启用外部插件。
- 原版 Faceit 可以保留并启用；只检查本插件自身的重复 RNA/安装冲突。
- 隔离 `bpy.ops.mianling.*`、`Scene.mianling_*` 等 RNA、Blender 类名称、地标、面部骨架、控制器标识、顶点组、临时动作及部分临时数据。
- 从原始 `.blend` 库按模板名称载入新对象指针，然后使用面灵的运行时名称；原 `.blend`、`.face`、`.json` 资源文件保持不变。
- 默认面捕端口更改为 Face Cap 19001、Live Link Face 21111、iFacialMocap 49984；发送端需要对应配置。
- 增加旧 Faceit/旧共享引擎拥有的角色识别保护；不要对同一已绑定角色再次绑定。
- 保留 `ai_face_prep` 扩展 ID、原几何流程、骨骼内部结构及 ARKit 标准形态键。
- 旧 3.0.0 工程不会自动迁移原共享 Faceit 标识；在原始网格副本中重新绑定。不要覆盖原工程。
- 资源授权仍需核查，GPL 及原作者署名保留。
- 尚未进行 Blender 实机共存及几何验收。
