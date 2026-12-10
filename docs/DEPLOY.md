# Strategy Lab 2.1 原地址更新与回退

日期：2026-12-08。当前交付为本地可部署版本，尚未提交到 GitHub、尚未更新线上。

## 必须保留的部署信息

| 项目 | 值 |
| --- | --- |
| 原公开地址 | https://linwenli-strategy-lab.streamlit.app/ |
| GitHub 仓库 | https://github.com/linwenli154/strategy-lab |
| 分支 | main |
| 主文件 | app.py |
| 推荐 Python | 3.12，沿用之前已解决依赖兼容问题的版本 |

本地目录没有 `.git`，本次未伪造提交历史。已读取远程 main 的提交为 `d87ef584df3d37ea013177b54798a0c2627fc917`；发布前再确认是否有新提交，避免覆盖他人的改动。

## 更新同一个应用

1. 解压交付的 `Strategy-Lab-2.1-deploy.zip`。解压后的 `app.py`、`requirements.txt` 必须位于仓库根目录，保留 `data/`、`assets/fonts/`、`.streamlit/`、`docs/`、`tests/`、`scripts/` 层级。
2. 登录已有 GitHub 仓库。在现有 `main` 分支上传/替换这些文件。请提交**解压后的文件及文件夹**，不要只上传 ZIP；`.venv`、密钥、上传的私人财务文件不在发布包内。
3. 隐藏文件拖入不成功时，在 GitHub 通过 Add file → Create new file 创建或更新 `.streamlit/config.toml` 和 `.gitignore`，复制包内对应内容。字体 `assets/fonts/NotoSansSC.ttf` 必须一起上传，否则中文导出无法保证。
4. Commit changes 保存到原 `main`。不要删除 Streamlit 应用，不要新建应用，不要改 App URL。现有应用仍跟踪原仓库/分支/入口。
5. 在 Streamlit 原应用的 Manage app 查看构建日志。依赖安装与启动完成后，必要时使用 Reboot app。若仍运行旧模块，重启整个应用而不是仅刷新网页。
6. 用原链接打开新会话，检查工作台、快速体验、降价结果、追问、PDF/Word 下载。用未登录窗口及另一台设备验证公开访问。只有完成这一步，才能把状态写为“已上线”。
7. 输入自己的模型和 Tavily 密钥、确认费用/数据授权，执行 `docs/ACCEPTANCE.md` 的真实服务复测。不要把密钥放进 GitHub 文件或报告。

更新源代码触发应用更新的官方说明见 [Streamlit 管理应用](https://docs.streamlit.io/deploy/streamlit-community-cloud/manage-your-app)。服务界面变化时以现有应用的菜单为准。

## 网络和依赖

浏览器访问 Streamlit 网站；模型、搜索和原文读取由 Streamlit 服务器执行。因此是否能打开网站与服务器能否访问模型是两个独立问题。部署后要在真实云端分别测试；不要承诺某个 VPN 节点一定可用。

本地公共网页读取实测被 DNS 虚拟地址阻断：公共域名解析为 `198.18.0.0/15`，属于非公共可路由范围。请在运行服务器上使用正常公共 DNS/网络，或修复代理的 Fake-IP 配置。应用保留对内网、回环、非 HTTPS 地址的拦截，不通过放行任意内网地址解决此问题。

依赖已固定直接版本。云端 Python 3.12 的全新安装尚未在本轮实际执行；出现依赖错误时保留完整构建日志核对，不反复创建新站。

## 回退

改造前完整本地快照：`/Users/l/Documents/ChatGPT/Strategy-Lab-2.1-改造前-20261207-151816.tar.gz`。保留了原有未提交内容。

本地回退：先另存当前 2.1 目录，再将快照解压到独立目录核对文件，确认后替换原项目并按原启动命令运行。不要直接解压覆盖唯一版本。

线上回退：撤销本次发布提交，或将原提交的代码恢复为原分支的新提交，再重启同一个 Streamlit 应用。保留原 App URL。若上线后出现异常，先停止新增模型请求并导出可保留的成果，再进行回退。
