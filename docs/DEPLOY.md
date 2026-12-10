# Strategy Lab 2.1 原地址更新与回退

日期：2026-12-10。Strategy Lab 2.1 已通过 [PR #1](https://github.com/linwenli154/strategy-lab/pull/1) 合并到原仓库 `main`，同一 Streamlit 应用已运行新版；原网址和入口未变。

## 必须保留的部署信息

| 项目 | 值 |
| --- | --- |
| 原公开地址 | https://linwenli-strategy-lab.streamlit.app/ |
| GitHub 仓库 | https://github.com/linwenli154/strategy-lab |
| 分支 | main |
| 主文件 | app.py |
| 推荐 Python | 3.12；本轮未读取云端实际 Python 版本 |
| 主版本发布提交 | `fa6771447f36e8c3840caf6c3e1072c78b45c5dc` |
| 项目切换修复提交 | `051ffe22384237e994a28f2fc9a20400c0d89bc2` |

发布前 `main` 为 `d87ef584df3d37ea013177b54798a0c2627fc917`。40 个源文件先上传至 `release-2-1`，在分支提交 `bb1b500f2b7f53c55bde829169609326acf99bea` 上逐文件 SHA-256 核对全部一致，再通过 PR 合并；原有 `.streamlit/.gitignore` 保留。记录见 `output/verification/remote-release-audit.json`。

## 本次云端复测与访问限制

同域 [嵌入入口](https://linwenli-strategy-lab.streamlit.app/?embed=true) 已实际显示 2.1，完成快速体验、财务页图表、降价 20 元、演示追问及 PDF/Word 下载：利润 390000 元、盈亏平衡 6061 件、维持基准利润 12021 件；继续问单位成本上涨 10% 后，利润为 210000 元，维持基准利润需 14692 件。页面明确这些回答来自本地规则，没有调用外部 AI。

实际下载的 PDF 为 5 页，已逐页渲染查看，中文、表格未见乱码或裁切；Word 文件的 ZIP 完整性通过。两者均含 390,000、12,021 及虚构、未调用外部模型、程序测算说明。记录见 `output/verification/cloud-export-check.json` 和 `deployment-20261210.json`。云端 Word 未在原生 Word 中复核。

**当前代理网络下，普通根地址仍在 `share.streamlit.io` 认证跳转遇到 `source IP address not allowed`。** 原网址没有改变，嵌入入口验证成功也不代表根地址网络问题已修复。无代理网络、未登录窗口及另一台设备的完整公开访问仍需复核。

真实模型和 Tavily 调用均为 0 次；模型设置页可打开，空密钥时测试按钮禁用。真实研究端到端验收仍未完成。

无密钥新建企业研究已验证会明确显示缺少模型ID/密钥及调用授权，不生成伪研究结果；其中项目选择器的 Streamlit 警告已修复，新增回归后 96 项测试通过（5.74秒）。修复补丁已发布，云端新会话从快速体验切换到新企业研究时已无该警告，当前项目与缺少密钥提示正确。

## 后续更新同一个应用

1. 解压交付的 `Strategy-Lab-2.1-deploy.zip`。解压后的 `app.py`、`requirements.txt` 必须位于仓库根目录，保留 `data/`、`assets/fonts/`、`.streamlit/`、`docs/`、`tests/`、`scripts/` 层级。
2. 登录已有 GitHub 仓库，从当前 `main` 创建发布分支并上传/替换这些文件，核对清单后通过 PR 合并回 `main`。请提交**解压后的文件及文件夹**，不要只上传 ZIP；`.venv`、密钥、上传的私人财务文件不在发布包内。
3. 隐藏文件拖入不成功时，在 GitHub 通过 Add file → Create new file 创建或更新 `.streamlit/config.toml` 和 `.gitignore`，复制包内对应内容。字体 `assets/fonts/NotoSansSC.ttf` 必须一起上传，否则中文导出无法保证。
4. 合并发布 PR 到原 `main`。不要删除 Streamlit 应用，不要新建应用，不要改 App URL。现有应用仍跟踪原仓库/分支/入口。
5. 在 Streamlit 原应用的 Manage app 查看构建日志。依赖安装与启动完成后，必要时使用 Reboot app。若仍运行旧模块，重启整个应用而不是仅刷新网页。
6. 用原链接打开新会话，检查工作台、快速体验、降价结果、追问、PDF/Word 下载。分别记录云端版本已运行与普通公开访问是否通过；用未登录窗口及另一台设备验证公开访问。访问受网络限制时保留具体限制，不将部分复测写成全网可访问。
7. 输入自己的模型和 Tavily 密钥、确认费用/数据授权，执行 `docs/ACCEPTANCE.md` 的真实服务复测。不要把密钥放进 GitHub 文件或报告。

更新源代码触发应用更新的官方说明见 [Streamlit 管理应用](https://docs.streamlit.io/deploy/streamlit-community-cloud/manage-your-app)。服务界面变化时以现有应用的菜单为准。

## 网络和依赖

浏览器访问 Streamlit 网站；模型、搜索和原文读取由 Streamlit 服务器执行。因此是否能打开网站与服务器能否访问模型是两个独立问题。部署后要在真实云端分别测试；不要承诺某个 VPN 节点一定可用。

本地公共网页读取实测被 DNS 虚拟地址阻断：公共域名解析为 `198.18.0.0/15`，属于非公共可路由范围。请在运行服务器上使用正常公共 DNS/网络，或修复代理的 Fake-IP 配置。应用保留对内网、回环、非 HTTPS 地址的拦截，不通过放行任意内网地址解决此问题。

依赖已固定直接版本。云端已成功运行新版和报告导出，但本轮未读取完整构建日志或云端 Python 版本，不能宣称验证了 Python 3.12 的全新安装。出现依赖错误时保留完整构建日志核对，不反复创建新站。

## 回退

改造前完整本地快照：`/Users/l/Documents/ChatGPT/Strategy-Lab-2.1-改造前-20261207-151816.tar.gz`。保留了原有未提交内容。

本地回退：先另存当前 2.1 目录，再将快照解压到独立目录核对文件，确认后替换原项目并按原启动命令运行。不要直接解压覆盖唯一版本。

线上回退：撤销本次发布提交，或将原提交的代码恢复为原分支的新提交，再重启同一个 Streamlit 应用。保留原 App URL。若上线后出现异常，先停止新增模型请求并导出可保留的成果，再进行回退。
