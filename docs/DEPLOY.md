# Strategy Lab 2.2 原地址更新与回退

日期：2026-12-11。**当前 2.2 已完成本地开发与回归，尚未发布；线上基线仍为 2.1。** 本文件记录保留原网址的部署步骤，不以本地运行或生成发布包代替上线证据。

## 保留的部署信息

| 项目 | 值 |
| --- | --- |
| 原公开地址 | https://linwenli-strategy-lab.streamlit.app/ |
| GitHub 仓库 | https://github.com/linwenli154/strategy-lab |
| 部署分支 | main |
| 主文件 | app.py |
| 2.2 发布分支 | release-2-2 |
| 升级前 main | `9ce5b732e19afcce452ae6b6b979e59300d72f56` |
| 2.2 发布提交 | 尚未发布，待原站复测后记录 |
| 推荐 Python | 3.12；本地验证使用 3.13，未读取当前云端 Python 版本 |

2.2 升级前完整本地快照：`/Users/l/Documents/ChatGPT/Strategy-Lab-2.2-升级前-20261211-135346.tar.gz`。基线测试为 96 passed in 7.99s，记录见 `output/verification/v22/baseline.json`。2.2 本轮最终回归为 225 passed in 6.23s，记录见 `output/verification/v22/tests-final.txt`。

## 发布包和凭据边界

运行 `python scripts/package_release.py` 生成 `output/release/Strategy-Lab-2.2-deploy.zip`、清单及 SHA-256。清单按源码白名单打包，补充 `provider_catalog.py`、`research_options.py`、`case_library.py`、`hosted.py`；保留原入口、兼容模块、依赖、中文字体及配置。数据只收录既有四个财务模板/虚构样例，不递归收录未来用户文件。

发布包排除 `.streamlit/secrets.toml`、环境文件、虚拟环境、缓存、上传数据和整个 `output/`。包内的 `release-manifest.json` 是本次本地文件清单；生成时间或文件哈希不证明这些内容已部署。真实研究案例只有经过来源核验与脱敏、明确加入发布白名单后才可公开，不能自动收录私人运行记录。

个人模式无需维护者把共享密钥写入仓库。托管模式保持默认关闭；如需开放，依照 [HOSTED_SETUP.md](HOSTED_SETUP.md) 在原应用 Streamlit Secrets 中一次性配置专用服务，完成真实签名验证和可靠预算，不把密钥放到 GitHub 文件或日志。未配置托管不影响案例与本地分析。

## 更新同一个应用

1. 完成并保存 [2.2 验收表](ACCEPTANCE_2_2.md) 的本地结果，重新生成最终发布包。解压后的 `app.py`、`requirements.txt` 位于仓库根目录，保留 `data/`、`assets/fonts/`、`.streamlit/`、`docs/`、`tests/`、`scripts/` 层级。
2. 从原 `main` 创建或更新 `release-2-2` 分支，上传/替换解压后的源文件。不要仅上传 ZIP，不删除原仓库，也不将用户上传文件或密钥加入分支。
3. 核对远程分支文件与本次 manifest 的逐文件 SHA-256，查看差异和额外文件。原有 `.streamlit/.gitignore` 可保留。隐藏配置无法拖入时，使用 GitHub 文件编辑界面按准确路径创建；中文字体 `assets/fonts/NotoSansSC.ttf` 必须保留。
4. 将发布 PR 合并到原 `main`。**不要新建或删除 Streamlit 应用，不改 App URL、仓库绑定、部署分支或 app.py 入口。**
5. 在原应用 Manage app 查看构建日志，等待安装与启动完成；需要时 Reboot app。代码结构改变后只刷新网页可能仍留旧进程，应重启同一应用。
6. 用原链接建立新会话，实测 2.2 首屏、无密钥路径、连接向导、降价结果、财务页、报告及实际下载。分别记录“云端版本运行”和“公开网络可访问”；未登录窗口/其他设备访问需单独验证。
7. 记录最终 main 提交、部署时间、实际地址、云端 Python（若可读）、浏览器与文件证据，更新本文件、README 和验收表。真实模型和搜索必须另有实际服务记录，不能因为网页成功启动就标为通过。

代码提交触发应用更新的官方说明见 [Streamlit 管理应用](https://docs.streamlit.io/deploy/streamlit-community-cloud/manage-your-app)。服务界面变化时以原应用现有菜单为准。

## 当前验证与网络限制

2.2 本地已真实完成免配置案例、降价 590000 → 390000、盈亏平衡 6061 件、维持基准利润 12021 件及报告同步。实际下载 PDF 和 DOCX 分别检查 5 页，数字、中文、图表一致。详细证据见 [EXPORT_VERIFICATION_2_2.md](EXPORT_VERIFICATION_2_2.md)。这仍是本地结果，尚不是 2.2 云端复测。

当前实际公共网页读取 `https://docs.streamlit.io/deploy/streamlit-community-cloud` 被安全校验拒绝，提示“不允许访问本机或内部网络。” 当前网络 DNS/代理解析触发私网地址限制。记录见 `output/verification/v22/source-and-hosted-probe.json`；不能将该尝试写成联网通过，也不能通过放行任意内网地址来解决。部署后应在 Streamlit 服务器网络重新验证。

浏览器访问网站；模型、搜索和原文读取由应用服务器发出请求，因此访问网站与服务器访问供应商是两个独立问题。不要承诺某个 VPN 节点一定可用。真实模型、Tavily、外部 Redis 调用本轮均为 0 次，托管明确未开放。

## 2.1 历史部署记录

2.1 经 [PR #1](https://github.com/linwenli154/strategy-lab/pull/1) 合并，主版本提交 `fa6771447f36e8c3840caf6c3e1072c78b45c5dc`；项目选择器修复提交 `051ffe22384237e994a28f2fc9a20400c0d89bc2`。随后文档更新形成上述升级前 main 基线。

2026-12-10 曾通过同域 `/?embed=true` 实测 2.1 快速体验、计算、追问、PDF/Word 下载；普通根地址在当时代理网络的 `share.streamlit.io` 认证跳转出现 `source IP address not allowed`。嵌入入口可用不代表根地址网络问题已修复，也不代表 2.2 已上线。历史证据保留在 `output/verification/deployment-20261210.json`、`cloud-export-check.json` 和 `docs/ACCEPTANCE.md`。

## 回退

本地回退：先另存当前 2.2 工作目录，再将升级前快照解压到独立目录核对；不要直接覆盖唯一副本。按原启动方式恢复。

线上回退：将 `9ce5b732e19afcce452ae6b6b979e59300d72f56` 的源文件恢复为原 `main` 的新提交，或撤销对应 2.2 发布提交，再重启同一 Streamlit 应用。保留 App URL 与 app.py。若已开放托管，先将服务端 `enabled` 设为 false 停止新请求；不要清空或更换预算账本。保留已有成果及排错记录后再回退。
