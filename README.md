# Strategy Lab 2.1

AI 驱动的企业战略与经营决策。以 `docs/SPEC_2_1.md` 为最新需求，在原 Streamlit 项目上重构。

**交付状态（2026-12-10）：2.1 已发布到原 Streamlit 应用，本地 96 项自动化测试通过（2026-12-10 回归；此前为 95 项）。云端快速体验、计算、演示追问和报告下载已复测；真实模型与 Tavily 端到端验收仍待有效凭据、调用授权和可访问网络。当前对外称 AI 辅助研究平台。**

原地址保留：[Strategy Lab](https://linwenli-strategy-lab.streamlit.app/)。更新同一 GitHub 仓库 `linwenli154/strategy-lab` 的 `main` 分支、入口 `app.py`；不新建 Streamlit 应用。

发布经 [PR #1](https://github.com/linwenli154/strategy-lab/pull/1) 合并，提交为 `fa6771447f36e8c3840caf6c3e1072c78b45c5dc`。本次云端复测使用同域 `/?embed=true` 显示的 2.1 页面；当前代理网络下，普通根地址访问仍在 `share.streamlit.io` 认证跳转遇到 `source IP address not allowed`。这项网络问题尚未解决，不能据此承诺所有网络均可直接打开。详见 `docs/DEPLOY.md` 和 `docs/ACCEPTANCE.md`。云端无密钥研究中发现的项目选择器警告已修复，补丁 `051ffe22384237e994a28f2fc9a20400c0d89bc2` 已发布并在线复测通过。

## 启动

推荐部署使用 Python 3.12；本地验收环境为 Python 3.13。已有环境可双击 `启动网站.command`，或运行：

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m streamlit run app.py
```

打开终端打印的本地网址。若开发过程中模块结构变更而预览提示找不到导入，停止旧进程并重新运行上述命令。

## 两条独立路径

- **快速体验**：工作台点击「快速体验」进入虚构消费电子案例。研究文案为预置，财务、利润、销量门槛及建议由代码按当前参数重算。演示模式不会进入模型或搜索调用；无密钥也可使用。
- **自主研究**：输入企业问题（可选填全称、股票代码），连接真实模型后「开始自动研究」。模型提出任务及工具动作，程序校验后执行独立搜索、HTML/PDF 原文读取、字段校验、注册计算和报告。失败保留证据及缺口，不加载演示替代。

五个模块：工作台 → 企业研究 → 财务分析 → 战略推演 → 决策报告。顶部导航可直接切换；全局助手支持弹出对话和电脑右侧固定。

## 模型与联网

「模型与连接」统一配置 OpenRouter、DeepSeek 或兼容 Chat Completions API。填写服务商支持的模型 ID 和会话密钥，确认调用授权；连接测试区分未测试、已验证、不可用。通过 OpenRouter 可以选择不同厂商，是否支持工具以实际测试为准。支持原生工具调用或经过校验的结构化动作；不执行模型生成的代码。

联网由独立 Tavily 搜索密钥及授权控制。检索摘要仅为线索，原文读取和字段校验后才进入财务计算。模型接口、搜索及原文请求由应用服务器发起，访问者浏览器不直接连接这些接口。默认关闭联网，不声称离线资料实时。

每次研究有独立编号和记录，显示实际模型、任务、来源、公式、失败、耗时和可用的用量信息。工具次数、补查轮数、超时和请求预留预算可配置；费用只是估算，无法替代服务商账户的硬额度限制。连接测试也可能计费。取消停止后续步骤，已经发出的请求不能撤销费用。失败只允许手动有限重试。

外部文档：[DeepSeek 工具/思考模式](https://api-docs.deepseek.com/guides/thinking_mode/)、[Tavily Search](https://docs.tavily.com/documentation/api-reference/endpoint/search)。当前适配器使用 DeepSeek 非思考模式，不展示内部推理内容。

## 数据口径与隐私

上传支持 CSV/XLSX、工作表选择、字段映射及下载模板。币种、单位、期间、单期/累计、企业与合并范围都参与校验。缺值不当零，期初/期末冲突暂停相关指标。公开字段附原文位置、记录编号和访问时间；冲突或刷新会使旧计算失效。用户上传表不会被自动研究静默覆盖。

模拟使用人民币元、月度单品/业务单元假设。集团收入不能直接变成单品售价或销量。营销和其他费用只填未计入单位成本、固定费用的增量。经营利润不等于税后净利润；模型不自动预测需求或市场份额。

密钥只放在当前会话，不写入仓库、报告、研究记录。上传文件在运行网站的服务器当前会话内处理；默认不发给模型。需明确授权后才发送指标和模拟摘要，接收方在界面显示。切换模型撤回数据授权，切换服务商清除旧密钥。项目、模式、企业的输入与对话独立；刷新、断连、休眠或重启可能丢失会话，重要成果请下载。

## 验证

```bash
python -m pip install pytest
python -m pytest -q
```

默认测试全部使用本地数据或模拟服务，不使用真实密钥、不收费。真实验证为独立脚本，只有明确授权并设置自己的环境变量才执行：

```bash
python scripts/verify_live.py --authorize --provider OpenRouter --model 你的模型ID --budget 0.5
```

所需环境变量为 `STRATEGY_MODEL_API_KEY`、`TAVILY_API_KEY`，不要写入代码、日志或截图。预算分别作用于首问和追问；实际收费以服务商为准。脚本只能证明实际动作路径，最终数据及结论还需人工核对。

## 代码与交付文件

| 文件 | 职责 |
| --- | --- |
| `app.py`、`ui.py`、`state.py` | 五模块、助手、会话隔离和结果失效 |
| `settings_ui.py`、`providers.py` | 授权、服务商适配、独立搜索和请求边界 |
| `engine.py`、`evidence.py` | 动态任务、补查、原文证据、固定计算与研究记录 |
| `analysis.py`、`financial_import.py` | 财务导入、口径校验、指标及场景公式 |
| `demo.py` | 纯本地虚构案例 |
| `reporting.py`、`assets/fonts/` | 中文 PDF、Word、图表与字体授权 |
| `docs/ACCEPTANCE.md` | 逐项验收及真实/模拟/未验证边界 |
| `docs/DEPLOY.md` | 原地址更新与回退步骤 |
| `docs/DEMO_SCRIPT.md` | 2–3 分钟面试演示及准确答复 |

旧 `research.py`、`workflow.py` 保留兼容；新入口不导入旧研究流程。验收文件存于 `output/verification/`，不用于生产数据。发布包排除环境、密钥、缓存和临时测试输出。
