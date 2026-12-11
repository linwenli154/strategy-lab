> 内部适配资料：本文保留六类服务商及旧个人连接向导的代码契约。当前访客只见 AI 研究 / 本地研究，不选择服务商、不输入密钥；新后台服务见 [FREE_MODELS.md](FREE_MODELS.md)。本文不代表这些服务已在当前前台开放或真实验证。

# Strategy Lab 2.2 服务商接入核对

核对日期：2026-12-11。本文记录官方资料与代码契约，不代表任何账户已经成功连接。

实现文件：`providers.py`；引导及模型目录：`settings_ui.py`、`provider_catalog.py`。
测试中的替身响应只验证适配、校验和错误处理，不能作为真实 AI、真实搜索或工具能力验收。

## 统一契约

- Provider 字符串为 `OpenRouter`、`DeepSeek`、`通义千问`、`豆包`、`Kimi`、`兼容 API`；保留 `自定义兼容 API` 旧别名。
- `endpoint` 可传官方 base 或完整 Chat Completions URL；向导存完整 URL。
- 固定厂商只接受本厂商官方域名和对话路径，不会把密钥切换到另一个厂商重试。自定义兼容 API 继续接受明确填写的公开 HTTPS 完整接口。
- DNS 私网检查和携带认证的重定向拦截保持启用。接口不得包含用户名或密码；固定厂商接口不接受查询参数或 fragment，自定义兼容 API 保留 2.1 的非敏感版本查询参数支持。
- `decide()` 保留 2.1 的 `action`、`arguments`、`usage`、`provider`、`model`，新增 `tool_mode` 与 `actual_model`。
- `tool_mode=native` 仅来自真实响应的 `tool_calls`；JSON 动作回退为 `structured`，即使请求传了原生 tools 也不能标作原生已验证。
- `model` 是请求型号；`actual_model` 是响应实际型号。服务商未返回有效型号时为 `None`，不拿请求名称冒充实际型号。
- 仅解析最终 `content` 和工具参数，不把 `reasoning_content`、上游完整错误或密钥写入结果。工具调用失败不自动降级、换模型或增加费用上限。
- `test_connection()` 必须收到非空文本才通过，它只测试回答，不宣称工具或联网搜索已通过。模型输出截断或只有思考内容均失败。

## DeepSeek

- [密钥入口](https://platform.deepseek.com/api_keys)
- Base：`https://api.deepseek.com`；也接受其 `/v1` 兼容路径。
- 当前官方型号：`deepseek-flash`、`deepseek-v4-pro`。`deepseek-flash` 对应 V4.1-Flash；不继续把退役别名作为推荐项。
- 模型目录：`GET https://api.deepseek.com/models`，`data[]`；能力字段可能缺省。
- 当前策略为 `thinking:{"type":"disabled"}`，避免无状态研究步骤需要回放思考内容。原生工具使用 `tool_choice:auto`、`parallel_tool_calls:false`。
- 按实际输入/输出用量计费，不承诺免费额度。

依据：[首次调用](https://api-docs.deepseek.com/)、[模型目录](https://api-docs.deepseek.com/api/list-models/)、[工具调用](https://api-docs.deepseek.com/guides/tool_calls/)、[型号和计费](https://api-docs.deepseek.com/quick_start/pricing/)。

## OpenRouter

- [密钥入口](https://openrouter.ai/settings/keys)
- Base：`https://openrouter.ai/api/v1`。
- 用户模型列表：`GET /models/user`；全量目录：`GET /models`。列表含 `supported_parameters`、模态及价格元数据，但元数据不是实际调用结果。
- 免费预设 `openrouter/free` 按请求能力选择可用免费模型；它是路由，响应实际型号可能变化。免费推理仍有频率和日调用限制，独立检索费用另计。
- 判断工具能力使用目录提示加真实探针；JSON 动作回退仍必须显示结构化调度。

依据：[用户模型列表](https://openrouter.ai/docs/api/api-reference/models/list-models-filtered-by-user-provider-preferences-privacy-settings-and-guardrails)、[模型字段](https://openrouter.ai/docs/api/api-reference/models/list-all-models-and-their-properties)、[免费路由](https://openrouter.ai/openrouter/free)、[工具调用](https://openrouter.ai/docs/guides/features/tool-calling)。

## 通义千问 / 阿里云百炼

- [北京密钥](https://bailian.console.aliyun.com/cn-beijing/model/settings/api-key)、[新加坡密钥](https://bailian.console.aliyun.com/ap-southeast-1/model/settings/api-key)。其他地域通过官方地域页进入。
- 推荐生产 base：`https://{WorkspaceId}.{region}.maas.aliyuncs.com/compatible-mode/v1`，从密钥创建窗口复制 API Host，不能猜 Workspace ID。
- 支持地域：`cn-beijing`、`ap-southeast-1`、`cn-hongkong`、`us-east-1`、`eu-central-1`、`ap-northeast-1`。
- 存量域名分别为 `dashscope.aliyuncs.com`、`dashscope-intl.aliyuncs.com`、`cn-hongkong.dashscope.aliyuncs.com`、`dashscope-us.aliyuncs.com`。官方说明旧 DashScope 域名从 2026-09-30 起不加新特性。
- 各地域密钥、地址、模型列表独立。配置 `region` 必须与 endpoint 地域相同；代码不能离线判断密钥自身地域，须由真实响应确认。
- 新域名模型目录是同 origin 的 `/api/v1/models`，响应为 `output.models[].model`，有分页。它不是 `/compatible-mode/v1/models`。旧域名目录未完整核实，向导不宣称刷新可用。
- 预设 `qwen3.7-plus`（均衡）、`qwen3.8-flash`（成本优先）。请求发送 `enable_thinking:false`；按一次一动作执行。
- 官方注明 Qwen 的 `tool_choice:required` 在非思考模式也不能保证调用，思考模式不支持。探针须检查实际返回动作，不能用 HTTP 200 判定原生能力。
- 免费额度仅北京地域、受实名认证和有效期限制，具体额度以控制台为准；默认用尽转按量付费。可开启免费额度用完即停；`AllocationQuota.FreeTierOnly` 显示为额度到期/用尽，不显示为密钥错误。

依据：[地域与域名](https://help.aliyun.com/zh/model-studio/regions/)、[OpenAI 兼容对话](https://help.aliyun.com/zh/model-studio/qwen-api-via-openai-chat-completions)、[模型目录](https://help.aliyun.com/zh/model-studio/list-models)、[型号选择](https://help.aliyun.com/zh/model-studio/text-generation-model/)、[工具调用](https://help.aliyun.com/zh/model-studio/qwen-function-calling)、[免费额度](https://help.aliyun.com/zh/model-studio/new-free-quota)。

## 豆包 / 火山方舟

- [密钥入口](https://ark.volcengine.com/region:cn-beijing/apikey)
- Base：`https://ark.cn-beijing.volces.com/api/v3`。这里是普通推理 API，不使用 Coding Plan 地址。
- 模型目录：`GET /models`，`data[]`；含 `features.tools.function_calling`、模态和 token 限制。
- 当前官方示例预设：`doubao-seed-2-1-pro-260915`。`model` 也允许用户真实的推理接入点 ID（`ep-...`）。不能根据任意接入点 ID 推断其背后的模型能力。
- `doubao-seed-*` 使用文档支持的 `thinking:{"type":"disabled"}`；对不透明接入点不擅自发送思考开关。工具请求使用 `parallel_tool_calls:false`。`max_tokens` 与 `max_completion_tokens` 不同时发送。
- 新客试用按模型分别计算，实际额度看控制台；可用安心体验模式，在赠额接近耗尽时停止，不能把试用表述为无限免费。

依据：[Base 与鉴权](https://docs.volcengine.com/docs/ark/base-url-and-authentication?lang=en)、[Models API](https://docs.volcengine.com/docs/ark/models-api?lang=en)、[Chat API](https://docs.volcengine.com/docs/ark/chat-api?lang=zh)、[免费额度](https://docs.volcengine.com/docs/ark/free-inference-quota?lang=zh)。

## Kimi / Moonshot 国内开放平台

- [密钥入口](https://platform.kimi.com/console/api-keys)
- Base：`https://api.moonshot.cn/v1`；目录 `GET /models`。平台网页更名为 Kimi，API 域名仍是 Moonshot。
- 国内 `platform.kimi.com` 与国际 `platform.kimi.ai` 的密钥不可混用；Kimi Code、会员和开放平台 API 分别计费。
- 推荐 `kimi-k3.1-pro`；高速版为 `kimi-k3.1-pro-highspeed`。`kimi-k2.5`、`moonshot-v1-*`、`kimi-latest` 已下线；K2.6/K2.7 Code 对新用户不开放且官方计划 2026 年 12 月底下线，不作新用户预设。
- K3.1 始终思考，不能关闭。发送 `max_completion_tokens`，不发送 `thinking:disabled`。该上限包含思考和回答，不自动提高或重试。默认 `reasoning_effort=low`，明确配置可用 `low/high/max`；固定采样参数不发送。
- 连接探针建议 2048 tokens；较小预算导致截断应如实失败，不能把只有思考、空回答标作成功。
- 官方多轮工具流程要求原样回放完整 assistant message。现有研究引擎按每步证据快照重新请求，返回结果不保存思考内容；如以后改为完整历史回放，须独立实现内部消息管理，不能把思考内容展示给用户。
- 费用按账户和实际用量；新客券条件及适用模型看控制台，不能将普通 Pro 的权益推断到高速版。官方当前不建议生产使用正在更新的内置搜索，继续使用独立搜索服务。

依据：[模型清单与下线信息](https://platform.kimi.com/docs/models)、[模型目录 API](https://platform.kimi.com/docs/api/list-models)、[K3.1 接入、参数与费用条件](https://platform.kimi.com/docs/guide/kimi-k3-1-pro-quickstart)。

## Tavily 独立检索

- [密钥入口](https://app.tavily.com/)
- `GET https://api.tavily.com/usage` 可验证认证并读取当前 key/account 用量，但不能代替搜索测试。
- 搜索使用 `POST https://api.tavily.com/search`、Bearer 密钥；默认固定 `search_depth:basic`，`include_usage:true`，不使用自动升级档位。
- basic 每次使用 1 credit，advanced 使用 2；月赠额及剩余额度以账户为准。
- 缺失 `results` 或其不是数组时失败；只有无来源的合法空数组也不能作为“搜索能力通过”的凭据。搜索摘要始终是线索，原文读取和证据校验另行执行。

依据：[Usage](https://docs.tavily.com/documentation/api-reference/endpoint/usage)、[Search](https://docs.tavily.com/documentation/api-reference/endpoint/search)、[创建密钥](https://help.tavily.com/articles/9170796666-how-can-i-create-an-api-key)。

## 验证边界与运行方式

本轮适配测试：

```sh
.venv/bin/python -m pytest -q tests/test_providers.py tests/test_providers_v22.py
```

真实验收使用 `scripts/verify_live.py`，只有明确 `--authorize` 且本地环境中有 `STRATEGY_MODEL_API_KEY`、`TAVILY_API_KEY` 才会发出请求。它不读取其他配置中的凭据。指定 `--provider`、`--model`，百炼再传 `--endpoint` 和 `--region`；Kimi 默认输出上限 5000，包含思考用量。费用预留是应用保护，不是服务商保证报价。

脚本记录请求型号和响应实际型号；`--structured-actions` 必须记录为结构化模式，不能当作原生工具验收。真实首问、追问、搜索、读取和计算必须在有授权凭据时完成；无凭据期间状态为“未执行真实调用”，不得由单元测试替代。
