# 后台免费模型服务

核对日期：2026-12-11。此模块用于新的访客流程：AI 研究、本地研究。访客不需要注册模型账号，也不填写密钥。管理员提供独立后台服务；若尚未配置，页面必须如实显示未开放，不能展示演示结果冒充 AI 分析。

## 已核实的官方边界

- OpenRouter 的 `openrouter/free` 会从当前可用的免费模型中随机选择，并按请求能力筛选。它不是固定型号，也不保证所有主流厂商均可用、永久免费、无限额度或稳定响应速度。实际上游型号应从响应 `model` 记录，未返回时保持未知。[官方免费路由说明](https://openrouter.ai/docs/guides/routing/routers/free-router)
- 请求仍需由管理员提供 OpenRouter API key，以 Bearer 认证；访客浏览器不持有该 key。[官方认证说明](https://openrouter.ai/docs/api_reference/authentication)、[管理员创建密钥](https://openrouter.ai/settings/keys)
- `provider.max_price` 可约束输入、输出、每次请求及图片价格；`allow_fallbacks=false` 禁止供应商回退。`data_collection=deny` 排除可能收集数据的供应商，但不等于全面的零保留承诺，也不保证存在符合该条件的免费模型。[官方路由参数](https://openrouter.ai/docs/guides/routing/provider-selection)
- 官方免费变体限额说明目前列出 20 次/分钟、累计购入不足 10 credits 的账户 50 次/日、达到该档的账户 1000 次/日。免费路由仍可能受到平台及上游限制，不能把这些数字解释为本应用对每位访客的承诺。限额可变化，应查看管理后台或 `GET /api/v1/key`。[官方限额与余额说明](https://openrouter.ai/docs/api_reference/limits)
- Tavily 是独立检索服务，使用 credits，不由 OpenRouter 免费模型覆盖。免费 credits、订阅与按量计费是不同安排；本模块不把检索宣传为永久无限免费。[官方检索额度说明](https://docs.tavily.com/documentation/api-credits)

## 管理员最小配置

仅在原 Streamlit 应用的 **Settings → Secrets** 中添加专用段，保留原网址，不把内容提交到 GitHub。模块不会借用访客个人连接、环境变量、旧托管服务配置或其他密钥。

```toml
[STRATEGY_FREE_AI]
enabled = true
model_api_key = "管理员在 OpenRouter 创建的独立服务密钥"
```

上述配置只开启本地数据 AI 分析的请求条件。它不等于真实连接测试通过；未实际调用前 `verified=false`。本地摘要发送前仍应由页面取得用户明确同意。上传内容只可按现有规则转成必要文本摘要；传输层拒绝多模态附件。

联网 AI 研究还需要：

```toml
# 同属 [STRATEGY_FREE_AI]，不是第二份命名段
search_api_key = "管理员的独立 Tavily 检索密钥"
search_no_overage_confirmed = true
# 默认 deny；只有管理员接受公开问题可能被供应商收集时才改成 allow
public_data_collection = "deny"
```

**只有在 Tavily 管理后台已落实免费/固定额度用尽即停止、无按量超额扣费时，才能设置 `search_no_overage_confirmed=true`。** 此值是管理员对上游硬停止配置的声明，不是程序已经查询到供应商计费设置的证明。本模块没有检测 Tavily 套餐配置的官方验证接口。若无法保证硬停止，不启用这个免费流程的搜索；有付费可能的托管检索继续使用原 `hosted.py` 持久预算方案，不得以此标志绕过它。没有搜索配置时，公开 AI 研究不能开始，本地分析可用且不宣称联网。

最短操作是：在 OpenRouter 创建独立服务密钥；先复制上面的三行配置并替换密钥即可让本地分析具备调用条件。需要联网研究时，再在 Tavily 的 Billing 核对使用免费 Researcher 套餐且未开通 Pay-as-you-go，取得独立检索密钥，并将第二段字段紧接在同一个 `[STRATEGY_FREE_AI]` 段内。官方目前列出的免费套餐为每月 1000 credits、无需信用卡，basic 搜索消耗 1 credit；这不是本应用保证的可用额度，管理员仍需核对账户实际套餐。无法确认无超额扣费时，保留搜索关闭。[Tavily 套餐及计费规则](https://docs.tavily.com/documentation/api-credits)

建议模型密钥使用独立账户/项目，关闭自动充值，保持非负的零余额或严格后台限制。不要误把“账户零余额”理解为“每个 key 的预算上限填 0”：官方文档说明预算耗尽可能直接阻止请求，甚至免费请求也可能因账户负余额失败。代码不充值、不切换付费模型、不提高额度；管理员应在自己的后台确认实际设置和真实响应。无需签名验证文件或 Redis 才能使用这个固定零价路由，因为参数和密钥来源已由后端约束；此说明不取消旧付费托管路径的验证或预算要求。

## 请求限制与费用边界

模型请求使用固定官方 endpoint `https://openrouter.ai/api/v1/chat/completions` 和 `openrouter/free`，传输层重新构造允许字段，强制：

```json
{
  "provider": {
    "allow_fallbacks": false,
    "require_parameters": true,
    "data_collection": "deny",
    "max_price": {"prompt": 0, "completion": 0, "request": 0, "image": 0}
  },
  "plugins": []
}
```

禁止传入其他 `models`、preset、付费 Web 插件和任意路由覆盖。默认结构化动作方式，不把模型能力预设冒充原生工具已验证。单次输出最多 3000 tokens、请求最多 60 秒、输入最多 100000 字符；没有自动重试。实际上游响应的 `usage.cost` 若存在且非零/无效，进程熔断并停止后续请求，公开状态同时显示不可用。缺少 `usage.cost` 时不伪造上游账单为零；零价限制是本地请求政策，供应商的最终行为仍需真实验证。熔断只能阻止后续调用，不能撤销已发生的上游行为。

每个研究标识最多 12 次模型调用、3 次检索；默认全服务 40 次/日、12 次/分钟，每访客 20 次/日、12 次/分钟，失败请求也计数。最多同时 2 个外部请求，单访客最多 1 个。计数使用进程锁，全日口径为 UTC；它不是跨副本/重启后保持的持久账本，也不能可靠识别清除会话后的同一个自然人，因此只用于滥用防护，不能承担付费保证。上游自己的限额和硬停止仍必须生效。

管理员可在同一 Secrets 段降低或有限度提高 `global_daily_limit`（上限1000）、`visitor_daily_limit`（上限100）、`global_minute_limit`（上限20）、`visitor_minute_limit`（上限20）。这些值不改变供应商允许的真实额度。当前运行时对象不允许序列化，公开状态不包含密钥或密钥指纹。每次真实请求前重读专用配置，密钥轮换、停用或数据策略变更会停止旧适配器，不把旧授权转移给新接收设置。

## 集成接口

- `get_service_status(purpose='public'|'local')`：无网络，仅返回配置就绪状态、原因与无秘密的 `public_config`。`available` 不代表实时供应商可用，`verification` 会明确尚未经真实请求验证。
- `get_service_runtime(purpose=...)`：后端对象，带公开 `config` 及隐藏凭据。**不要存入 Streamlit session、研究项目、日志、缓存导出或报告**。
- `make_research_services(runtime, visitor_id, request_id, purpose)`：构造受限 ModelAdapter 和可选 TavilySearch；local 始终返回 search=None。保持同一研究的 request_id 稳定以维持调用上限；追问可以使用新的请求标识，但仍受访客/全局额度约束。
- `public_config` 包含 `free_only=true`、用途匹配的 `authorized/online/search_authorized`、调用上限和模型费用政策0。引擎仍须执行这些调用上限，并将实际检索、已读取证据、实际响应型号分别记录；模型回答本身不构成已联网证据。

## 本次验证

执行 `tests/test_auto_service.py`、`tests/test_providers.py`、`tests/test_providers_v22.py`：**93 项通过**。所有上游响应均为单元测试替身，禁止真实网络请求；覆盖缺配置、严格搜索授权、隐私约束、禁止付费覆盖、密钥轮换、异常不重试、非零费用熔断、跨运行时限流、独立检索硬上限、实际型号记录和后台对象禁止序列化。

追加集成审查后，免费服务、引擎、旧托管保护及新旧供应商的相关测试共 **145 项通过**。新增测试通过真实代码链路验证了本地资料解析→受限适配器→报告、公开规划→检索→原文读取→报告，但外部结果仍全部使用明确测试替身。长资料请求保持有效 JSON，总长不超过 90000 字符；完整财务指标及计算输入保持原值，经营推演调用原 `simulate`，未提供的历史或指标明确标为省略。没有通过这些测试声称完成真实联网研究。

**尚未执行真实 OpenRouter 或 Tavily 调用。** 本次没有读取管理员真实凭据，没有验证免费池当前可用性、上游计费配置、模型质量或生产环境连接。管理员配置就绪后的真实验证应单独记录成功/失败，不以本页单元测试结果替代。
