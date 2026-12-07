# GitHub 发布操作（维护者）

## 0. 审查先于公开
本仓库是发布候选，不是已获授权的公开发行版。
原 16 项绑定资源未核实公开分发权，已经与源码和 Release 隔离。
源代码、翻译、嵌入第三方数据和 GPL 对应源码义务同样需要确认。
在确认权利前不要公开上传；资源提供者身份或 GPL 代码许可证不自动证明每项资源可再分发。
维护者审查通过后才填写根目录 `RELEASE_REVIEW.json`：
- `public_distribution_review` 改为 `approved`；
- 写入实际审查者 `reviewed_by` 和日期 `reviewed_on`，确认对应版本。
- 保留真实来源说明、原版权和 GPL 许可证。
这只是人工审查记录，不是许可证自动鉴定。不得为了绕过门槛随意填写。

## 1. 建立仓库
在确认有权上传后创建 GitHub 仓库。仅上传本 repository 目录里的内容（含 `.github` 等隐藏目录）。
不上传总包外层、`LOCAL_ONLY_DO_NOT_UPLOAD`、个人 GLB/FBX/.blend、密钥或插件配置文件。
使用 Git CLI 或 GitHub Desktop；下面示例需要替换为你自己的真实仓库地址：

```sh
git init
git add .
git commit -m "Prepare MianLing 3.1.4 release candidate"
git branch -M main
git remote add origin https://github.com/YOUR-ACCOUNT/YOUR-REPOSITORY.git
git push -u origin main
```

## 2. 测试
Actions 中运行 `Source checks` 和 `Universal extension release`（可先手动运行）。
前者为 Python 测试；后者包括 24 个原生 Blender 验证目标，下载官方 Blender 程序，实际运行需要网络、运行器配额和时间。
工作流输出一份统一 ZIP 与 SHA-256，不会为不同平台生成多个安装包。
任一原生矩阵失败时，自动创建草稿 Release 的任务不执行。
此总包中的预构建 Release ZIP 仅通过本地 Python/结构测试，尚未运行矩阵。
建议结合合法资源完成 docs/COMPATIBILITY.md 中的人工验收并记录结果。

## 3. 生成 Release 草稿
通过审查并提交审核记录后，在 GitHub：
Settings → Secrets and variables → Actions → Variables → New repository variable，
名称 `MIANLING_PUBLIC_RELEASE_APPROVED`，值 `true`。缺少该变量时仅构建和测试，不自动创建 Release。
然后打 tag，必须与 `blender_manifest.toml` 和 `bl_info` 版本一致：
```sh
git tag -a v3.1.4 -m "MianLing 3.1.4 preview"
git push origin v3.1.4
```
工作流先构建、测试，全部通过且审核记录/变量满足时使用 GitHub 自带 GITHUB_TOKEN 创建 `v3.1.4` 草稿预发行。
不需要在脚本中保存 PAT。草稿不会自动公开；维护者核对版本说明、附件校验、许可证、CI/人工测试结果后，手动点击 Publish release。
如果已有同名 Release，工作流不会覆盖。修改已公开版本应增加版本号，不移动已发布 tag。

## 4. 也可手动创建
在全部测试及审查通过之后，GitHub Releases → Draft a new release → 选择 `v3.1.4`，
粘贴 docs/RELEASE_NOTES.md 的内容；只上传同一版本的 `ai_face_prep-3.1.4.zip` 及 `SHA256SUMS.txt`，
标记 pre-release。GitHub 自动生成 Source code ZIP/TAR 属于源码归档，不是第二种安装包。
本地总包内的 Release 文件可用于测试；正式发布优先采用实际通过 CI 的产物。

## 后续版本
同步修改 manifest、`__init__.py` 的 `bl_info`、面板版本、缓存兼容版本、原 smoke 测试的版本判断与发布文档。
更新 RELEASE_REVIEW.json 为新版本待审状态；更新矩阵固定版本。重新运行全部测试和构建。
不将未核实资产或个人信息加入提交历史。

官方参考：https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax

## 安卓面捕客户端共同开源发布（独立审核）

OpenFaceMocap v2.1.0-alpha2 是推荐的安卓面捕测试客户端，APK 内标注 MIT License。
当前交付只有 APK，没有对应 Android 工程源码、完整版权及许可通知、依赖和模型授权清单；不修改现有面灵审查记录，也不将 APK 加入自动发布工作流。
在获得并审核上述材料、确认公开再分发权之后，才可以：
1. 将安卓源码作为独立子项目或单独 GitHub 仓库发布，保留真实 MIT 许可证及原版权、第三方许可。
2. 完成 Android → MianLing 的 UDP 协议、52 个槽位映射、头部旋转及录制导入的实际测试。
3. 将经过审查的 APK 作为独立 GitHub Release 附件，附对应 SHA-256；保持 Blender ZIP 为原统一跨平台安装格式。
4. 更新公开 README/Release 下载链接及已完成的测试、许可审核状态，不宣称尚未验证的兼容性。
苹果 Live Link Face 只链接到 App Store，不将其安装文件或源码纳入仓库。
在安卓源码及授权未补齐前，不上传 `LOCAL_ONLY_DO_NOT_UPLOAD/android/`。详见 [手机面捕指南](MOBILE_MOCAP.md)。
