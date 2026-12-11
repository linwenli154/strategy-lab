# 后台免费模型服务

核对日期：2026-12-11。此模块用于新的访客流程：AI 研究、本地研究。访客不需要注册模型账号，也不填写密钥。管理员提供独立后台服务；若尚未配置，页面必须如实显示未开放，不能展示演示结果冒充 AI 分析。

**本轮状态：已发布到原应用，完整离线回归 489 passed in 9.45s；真实端到端研究仍未通过。** 运行提交 `7275a8438403cfc2883f41f156d08db7ff5d85a8`，测试提交 `9846121f57202a7a700ad2e53f63c18b9b6f7de0`；11 个运行/测试文件已与远程 Git archive 逐字节核对一致。下文规则已随此运行版本发布，配置示例只含占位说明，不含实际密钥。

北京时间 2026-12-11 约 18:24，原问题“分析四川长虹集团近3年的经营状况，并找出重要问题”实际复验发出 **4 次模型请求、3 次切换、0 次模型回答，没有报告**：Muse 429 → Nvidia Super VL 404 → Gemma 26B 429 → Gemma 31B 429。 本轮仅证实自动尝试及失败记录保留；成功备用回答、真实请求超时后的切换、完整公共报告和新追问均未验收通过。连接硬截止和界面实时进度已通过自动化验证，尚不能称为真实供应商场景验证通过。没有证据确认整个免费账户共享额度已经耗尽。 供应商同期 UpstreamRequest `gen-1796984668-LsmZP52pO2FgJC3QpQNF` 确认 Gemma 31B 的 Google AI Studio 上游在 36 ms 返回 429；这不证明整体免费账户额度耗尽。本轮目录补查仅确认上述 4 个符合当前筛选条件的文本候选，均未取得回答，没有确认可安全直接新增的型号；目录会变化，此数量不代表长期可用性。完整证据与未通过项见 [双模块验收记录](ACCEPTANCE_WORKSPACE.md)。

**历史部署与验收范围：** 原 Streamlit 应用已保存独立模型与搜索凭据，并通过重新打开 Secrets 核对持久保存。此前真实公共研究、原文读取、追问和报告下载已通过；本地资料 AI 在保留 429、截断及未知结果记录后，通过修复版本的真实报告、追问和 Markdown 下载。上述历史运行提交为 `58f8c32f9ce6020b7ed45dd42c895b824ed9638a`，此前公共完整流程通过对应运行提交 `ea476a5`；`58f8c32` 的补充公共复验及间隔手动重试最终仍遇 429，未生成报告。后来的历史运行版本 `2902b55c460125f9a3437e219f8246072f284725` 曾发布至原应用，完整离线回归为 **437 passed in 8.76s**。该版本的本地首轮报告与一次追问分别由 Muse 成功回答；随后另一追问触发 5 次型号尝试、4 次切换，但 Muse 与两个 Gemma 限流，Nvidia 与 Liquid 不可用，未生成新报告，原报告完整保留。该历史版本的自动尝试已在线证实，跨型号成功回答尚未验收通过。上述结果不能代替本轮验收；完整记录见 [双模块验收记录](ACCEPTANCE_WORKSPACE.md)。

## 已核实的官方边界

- OpenRouter 的 `openrouter/free` 会从当前可用的免费模型中随机选择，并按请求能力筛选。它不是固定型号，也不保证所有主流厂商均可用、永久免费、无限额度或稳定响应速度。实际上游型号应从响应 `model` 记录，未返回时保持未知。[官方免费路由说明](https://openrouter.ai/docs/guides/routing/routers/free-router)
- 请求仍需由管理员提供 OpenRouter API key，以 Bearer 认证；访客浏览器不持有该 key。[官方认证说明](https://openrouter.ai/docs/api_reference/authentication)、[管理员创建密钥](https://openrouter.ai/settings/keys)
- `provider.max_price` 可约束输入、输出、每次请求及图片价格；`allow_fallbacks=false` 禁止供应商回退。`data_collection=deny` 排除可能收集数据的供应商，但不等于全面的零保留承诺，也不保证存在符合该条件的免费模型。[官方路由参数](https://openrouter.ai/docs/guides/routing/provider-selection)
- 官方免费变体限额说明目前列出 20 次/分钟、累计购入不足 10 credits 的账户 50 次/日、达到该档的账户 1000 次/日。免费路由仍可能受到平台及上游限制，不能把这些数字解释为本应用对每位访客的承诺。限额可变化，应查看管理后台或 `GET /api/v1/key`。[官方限额与余额说明](https://openrouter.ai/docs/api_reference/limits)
- 同一账户的免费型号共享平台免费额度。`error.metadata.limit_source` 可区分平台分钟限额 `openrouter_free_tier_per_minute` 与上游容量 `upstream_provider_shared_pool`；只看到 HTTP 429 或供应商名称不能断言是单型号额度。已知平台限额不能靠换免费型号解决，未能识别来源的限流只在本应用有限尝试范围内切换，不承诺能成功。[官方限流与切换说明](https://openrouter.ai/blog/tutorials/llm-api-rate-limits/)
- 官方 `models` 数组提供跨型号故障切换；本应用由站点控制每次实际请求和次数，不向上游发送该数组。目录的 `structured_outputs`、`response_format` 是能力声明；支持前者时使用远端严格 JSON Schema，不支持时只请求 JSON 对象，随后执行相同的本地严格报告或动作解析。两种路径都保留 `require_parameters=true`，不会把“返回合法 JSON”当作“报告或动作结构正确”。[官方型号切换](https://openrouter.ai/docs/guides/routing/model-fallbacks)、[官方结构化输出说明](https://openrouter.ai/docs/guides/features/structured-outputs)
- Tavily 是独立检索服务，使用 credits，不由 OpenRouter 免费模型覆盖。免费 credits、订阅与按量计费是不同安排；本模块不把检索宣传为永久无限免费。[官方检索额度说明](https://docs.tavily.com/documentation/api-credits)

## 动态目录与有限自动切换

站点从无认证的官方 `GET /api/v1/models` 读取当前目录，不把请求问题、文件摘要或密钥发给目录接口。候选必须同时满足：型号 ID 以 `:free` 结尾；`pricing.prompt`、`pricing.completion` 存在，且所有已公布价格字段都是有效的数值零；声明支持 `response_format`、`max_tokens`、文本输入输出及 `/api/v1/chat/completions`；上下文足以容纳保守估算的本次文本、固定格式说明与输出，已声明的输出上限也足够。`structured_outputs` 为可选能力，决定请求使用严格 Schema 还是 JSON 对象，不再作为进入免费候选的必要条件。未知价格、动态价格 `-1`、无效能力或重复 ID 不进入候选。目录查询的价格筛选只约束输入价格，不能代替逐项检查。[官方模型目录与价格字段](https://openrouter.ai/docs/api_reference/models)

候选还按官方思考能力选择请求参数：`mandatory=false` 使用 `enabled=false`；强制思考优先选择已声明的 `minimal`，其次为已声明的 `low`，`supports_max_tokens=true` 时使用 256 个思考 tokens；强制思考却未声明这些控制的型号排除。`supported_efforts:null` 按官方定义表示接受网关全部 effort 值，可用 `minimal`；省略该字段不等于 null。未声明推理参数时不发送该参数；旧目录缺失思考元数据时保留 `low` 兼容路径，不能称为已核实支持硬预算。[官方思考能力字段](https://openrouter.ai/docs/guides/best-practices/reasoning-tokens)

目录在当前进程缓存 5 分钟；近期正常结束过响应的型号优先，其他候选按声明的上下文长度与 ID 排序，不把该排序宣传为模型质量排名。型号 404 冷却一个目录缓存期（5 分钟），其他允许切换的失败型号冷却 60 秒，并移除近期成功偏好。偏好只反映请求返回情况，完整报告仍须通过原有格式、证据及任务完成校验。

一次逻辑模型调用（一次规划、报告或追问步骤）最多尝试 5 个不同免费型号，不反复重试同一型号。可切换情况包括单次安全请求截止（`request_deadline_exceeded`）、上游限流、未明确为平台共享限额的 429、型号 404，以及上游 502/503；已知平台共享限额、身份认证失败、账户或站点额度耗尽、费用异常、取消及整体等待期限耗尽不再切换。输出截断、空响应和结构错误仍如实失败，不将不完整结果交给后续动作。传输层继续设置 `allow_fallbacks=false`，由站点管理跨型号切换，每次都保留零价、严格参数和既有隐私政策。5 次只是本逻辑调用的尝试上限，55 秒总调度窗口和全部 `GUARD` 额度保持不变，实际可尝试次数还会受剩余时间及额度限制。

一次逻辑调用使用 55 秒总调度窗口，目录读取包含在内，最多分配 5 秒；每个模型请求最多分配 18 秒，并受配置上限及剩余窗口约束。`safe_request` 设置独立截止计时器，到期对已登记连接执行 shutdown，包括 TLS、响应头及正文读取阶段；不启动额外 HTTP 工作线程或无限重试队列。同步 DNS 无法被计时器强制中断，解析返回后再检查截止时间，过期则不继续连接或发送；因此仍不能保证整次调用恰在 18 秒或 55 秒内返回。关闭本地连接也不证明上游生成已取消。窗口耗尽后不启动备用请求，迟到结果不覆盖当前研究。

目录成功读取但没有合格、长度足够且不在冷却期的候选时直接返回暂不可用；仅目录网络获取失败（连接失败、超时、目录自身的 `request_deadline_exceeded` 或接口暂不可用）时允许降级为一次受同样约束的 `openrouter/free` 调用，不再继续切换，且仍须有剩余整体时间与额度。目录格式、来源或明确权限异常直接停止，不绕过核验。停止研究、撤销授权或后台配置变更会阻止后续备用请求；已经外发的内容不能撤回。官方 Chat Completions 与 provider 参数未提供已核实可用的推理服务端绝对 timeout；`preferred_max_latency` 属于软路由偏好，不是请求截止。Google、Google AI Studio 也不在支持断流取消生成的服务商范围内，本轮不借这些参数承诺上游停止。[路由参数](https://openrouter.ai/docs/guides/routing/provider-selection)、[流式取消边界](https://openrouter.ai/docs/api_reference/streaming)

**历史目录观察（严格 Schema 筛选口径）：** 北京时间 **2026-12-11 17:29:50** 的一次无认证公共目录观察返回 473 条记录，其中 `:free` 且所有已公布价格为零有 11 条；进一步筛选结构化参数、文本输出和 Chat Completions 接口后有 3 个候选：`meta/muse-ember-1.1:free`、`liquid/lfm-3-1.7b:free`、`nvidia/nemotron-3.5-super-vl:free`。这是当时仅接受远端严格 Schema 的目录筛选结果，不是本轮扩展后的固定数量、配置清单或可用性验收。[官方公共目录](https://openrouter.ai/api/v1/models)

**17:43 起的免费端点隐私核查：** Nvidia Super VL 和 Liquid LFM3 两个型号的官方模型页中，实际免费端点均标记 `training=true`、`retainsPrompts=true`；两者均有零价及 Schema 能力声明，但这些声明不能证明它们满足当前 `data_collection=deny`。这为备用端点与隐私条件不匹配提供了依据；具体一次 HTTP 404 的原因仍应以该次安全错误分类或路由诊断为准，不仅凭状态码归因，也不通过放宽隐私解决。[Nvidia 免费模型页](https://openrouter.ai/nvidia/nemotron-3.5-super-vl:free)、[Liquid 免费模型页](https://openrouter.ai/liquid/lfm-3-1.7b:free)

**17:45:59 起的其他免费端点核查：** 限定检查其余 8 个明确零价条目的官方模型页，找到以下 3 个独立型号的实际免费端点声明 `training=false`、`trainingOpenRouter=false`，支持文本输出、`response_format` 和 `max_tokens`，且有 262144 tokens 上下文：

| 型号 | 实际免费端点 | 输出格式能力 | 数据保留声明 |
| --- | --- | --- | --- |
| [`recursive/flint-v1.1:free`](https://openrouter.ai/recursive/flint-v1.1:free) | `recursive/bf16` | 支持 `response_format`，明确排除 `structured_outputs` | `retainsPrompts=true`，未列保留天数 |
| [`google/gemma-4-26b-a4b-it:free`](https://openrouter.ai/google/gemma-4-26b-a4b-it:free) | `google-ai-studio` | 支持 `response_format`，未声明 `structured_outputs`；最多 32768 输出 tokens | `retainsPrompts=true`、`retentionDays=55` |
| [`google/gemma-4-31b-it:free`](https://openrouter.ai/google/gemma-4-31b-it:free) | `google-ai-studio` | 同上 | 同上 |

这些是当时的非训练候选，**不是零保留端点，也不是已经真实调用通过的备用模型**。它们说明可在保持隐私和零价限制的同时扩展输出格式兼容性；每次请求仍需上游接受 `deny`，输出仍需本地严格校验。`~recursive/flint-latest:free` 指向同一 Flint 端点，不计为独立备用；ScaleDown 的非训练免费端点只声明工具调用能力，不满足本路径的格式与 token 参数要求；其余 3 个 Nvidia 免费条目的实际端点均标为可训练。上述历史观察不保证当前供应商容量、任意资料长度或报告质量；Flint 已被本轮新增思考能力条件排除。

**18:14:09 的思考能力观察（非调用验收）：** 2026-12-11 北京时间无认证读取官方目录，六个条目的完整 `reasoning` 对象如下；未出现的字段是省略，不当作 false，六者均未声明 `supports_max_tokens`。目录会变化，不固化为永久可用清单。[官方公共目录](https://openrouter.ai/api/v1/models)

| 型号 | 当时的完整 reasoning 对象 | 本轮策略 |
| --- | --- | --- |
| Muse Ember 1.1 free | `{"mandatory":true,"supported_efforts":["max","xhigh","high","medium","low","minimal"],"default_effort":"max"}` | `minimal`，不保证响应时长 |
| Nvidia Nemotron 3.5 Super VL free | `{"mandatory":false}` | 关闭思考；此前实际免费端点训练声明仍不符合默认 deny |
| Gemma 4 26B A4B free | `{"mandatory":false,"default_enabled":false}` | 关闭思考 |
| Gemma 4 31B free | `{"mandatory":false,"default_enabled":false}` | 关闭思考 |
| Liquid LFM3 1.7B free | `{"mandatory":true}` | 无已声明控制，排除 |
| Flint 1.1 free | `{"mandatory":true}` | 无已声明控制，排除 |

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

模型请求使用固定官方 endpoint `https://openrouter.ai/api/v1/chat/completions`。调用方入口仍为 `openrouter/free`，实际型号只能由后台目录筛选器选择，或在上述目录网络失败条件下使用一次免费路由。传输层重新构造允许字段，默认强制：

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

禁止传入其他 `models`、preset、付费 Web 插件和任意路由覆盖。公开规划的固定外层结构是：`action` 从登记动作枚举中选择，`arguments_json` 是完整 JSON 对象字符串。候选声明支持 `structured_outputs` 时，请求使用 `response_format.type=json_schema`、`strict=true`；否则使用 `response_format.type=json_object`，由后台给出同一固定结构要求。两种模式返回后都严格解码为原有工具参数对象，继续执行相同的动作枚举、参数、证据与计算校验；JSON 模式不提供远端 Schema 保证，非法字段、错误类型或不完整输出不能执行。这不等于原生工具调用，结构由后端重建，不接受任意调用方覆盖。[官方结构化输出说明](https://openrouter.ai/docs/guides/features/structured-outputs)

本地报告采用另一固定严格结构 `{report: string}`，同样根据候选能力选择远端严格 Schema 或 JSON 对象模式。两种模式使用相同本地严格报告解析，校验后只把正文交给原有页面，访客仍看到普通 Markdown 报告；旧兼容聊天默认行为保持不变。该报告结构在此前版本已取得真实报告与追问响应，本轮自动切换与 JSON 模式备用的在线表现另行验收；兼容端点仍可能限流或截断，届时如实失败，不能由一次成功推断永久稳定。

上例是所有候选共用的固定约束；`reasoning` 由后台按前述能力规则另行构造，不能统一写死为 `low`。目录网络失败后的一次 `openrouter/free` 仍保留 `low` 与 `exclude=true`，避免直接关闭动态路由中可能强制开启的思考；该兼容路径不能保证最终型号具有可控预算。`exclude=true` 仅防止返回推理内容，不减少推理所占 token。单次输出仍最多 3000 tokens（包含推理与正文）、输入最多 100000 字符；实际模型请求采用前述最多 18 秒的本地连接截止，不把它当成上游完成保证。`finish_reason=length` 仍判为失败，不执行不完整动作或展示成功报告。没有同时满足免费、隐私和参数能力条件的端点时如实失败，不降低约束。[官方推理参数说明](https://openrouter.ai/docs/guides/best-practices/reasoning-tokens)

为兼容 Gemma 4，后台将多个自身生成的 system 指令合并为单一首条 system 消息，用户与资料消息不提升角色。Gemma 4 官方格式支持 system，思考控制为 ON/OFF；Gemma 1–3 的“不支持 system”规则不能套用到 Gemma 4。关闭思考仍不是输出时长或质量保证。[Gemma 官方格式说明](https://gemma.ai/get-started/prompt-formatting/)

界面保留 65 秒等待期限和最多 2 个后台工作线程。即使界面停止等待或用户停止研究，已发出的后台请求仍可能继续处理；这不等于取消供应商请求，也不能据此认定没有用量或费用。新切换机制在每次备用请求前检查停止信号及剩余时间，不因切换重新开始界面计时。

切换只替换处理当前步骤的型号，继续使用同一份问题、前文、上次成功报告及已读取的证据；不会清空研究或把切换当作重新检索。后续请求失败时保留上次成功报告和下载入口，标明本次未完成，不用失败或迟到响应覆盖既有成果。当前会话没有成功报告时，不生成替代报告。

实际上游响应的 `usage.cost` 若存在且非零/无效，进程熔断并停止后续请求，公开状态同时显示不可用。缺少 `usage.cost` 时不伪造上游账单为零；零价限制是本地请求政策，供应商的最终行为仍需实际核对。熔断只能阻止后续调用，不能撤销已发生的上游行为。截断、空响应、动作格式失败也保留经过校验的实际模型、请求编号及上游数字用量；未知值保持未知，不保存响应正文、思考内容或密钥。

每个研究标识最多 12 次实际模型请求、3 次检索及 3 次实际目录读取；默认全服务 40 次/日、12 次/分钟，每访客 20 次/日、12 次/分钟。`GUARD` 在每次外发前独立检查并计数，包括失败的模型尝试、目录读取和搜索；目录缓存命中没有外发，不增加目录请求数。安全请求进度在开始、完成或失败时实时发布，记录请求类型与经过校验的型号、状态，不保存提示词、资料正文、思考或密钥；模型请求数、响应数与成功报告分别表示，界面停止等待不把仍在处理的请求当作从未发生。自动切换不会重置研究、访客或全局计数，界面模型尝试数不把目录读取算成模型响应。最多同时 2 个外部请求，单访客最多 1 个。计数使用进程锁，全日口径为 UTC；它不是跨副本/重启后保持的持久账本，也不能可靠识别清除会话后的同一个自然人，因此只用于滥用防护，不能承担付费保证。上游自己的限额和硬停止仍必须生效。

管理员可在同一 Secrets 段降低或有限度提高 `global_daily_limit`（上限1000）、`visitor_daily_limit`（上限100）、`global_minute_limit`（上限20）、`visitor_minute_limit`（上限20）。这些值不改变供应商允许的真实额度。当前运行时对象不允许序列化，公开状态不包含密钥或密钥指纹。每次真实请求前重读专用配置，密钥轮换、停用或数据策略变更会停止旧适配器，不把旧授权转移给新接收设置。

## 集成接口

- `get_service_status(purpose='public'|'local')`：无网络，仅返回配置就绪状态、原因与无秘密的 `public_config`。`available` 不代表实时供应商可用，函数本身不执行连接测试；特定研究是否真实成功以运行记录与下列验收证据为准。
- `get_service_runtime(purpose=...)`：后端对象，带公开 `config` 及隐藏凭据。**不要存入 Streamlit session、研究项目、日志、缓存导出或报告**。
- `make_research_services(runtime, visitor_id, request_id, purpose)`：构造受限 ModelAdapter 和可选 TavilySearch；local 始终返回 search=None。保持同一研究的 request_id 稳定以维持调用上限；追问可以使用新的请求标识，但仍受访客/全局额度约束。
- `public_config` 包含 `free_only=true`、用途匹配的 `authorized/online/search_authorized`、调用上限和模型费用政策0。引擎仍须执行这些调用上限，并将实际检索、已读取证据、实际响应型号分别记录；模型回答本身不构成已联网证据。

## 自动化测试与真实验收

**本轮完整离线回归为 489 passed in 9.45s，已发布并核对 11 个运行/测试文件。** 测试使用真实本地 socket、本地处理和明确外部响应替身，验证请求截止、进度同步、停止保护、来源读取失败恢复和模型策略；不证明外部 AI 实际可用。约 18:24 的原问题真实复验记录为 4 次请求、3 次切换、0 次回答、无报告。失败与切换记录保留正确，成功备用回答、真实超时后切换及新报告/追问均未通过。历史 `2902b55` 的 437 项回归与 Muse 成功继续保留，不用于宣称本轮通过。当前完整状态见 [双模块验收记录](ACCEPTANCE_WORKSPACE.md)。

初版适配测试曾为 **93 项通过**，追加集成审查后相关测试为 **145 项通过**。这两个历史结果的外部响应全部使用明确测试替身，不能作为当时已经完成真实联网研究的证据。

首次真实公共请求因输出达到长度限制失败，没有把截断内容当作成功报告。修复加入低推理强度、固定严格规划结构和安全响应诊断，未提高 3000 tokens 上限，也未放开付费回退或隐私限制。公共修复后的适配器针对性测试 **113 项通过**，当时完整回归为 **321 passed in 9.17s**；其后的本地报告结构修复通过 **142 项相关测试**。加入等待保护后的历史完整命令 `pytest -q tests` 结果为 **345 passed in 9.93s**，涵盖限流、截断、结构拒绝、不伪造报告及旧聊天兼容。这些是实际本地代码与明确外部响应替身测试，真实服务结果另列。测试范围限定在 `tests/`，不采集 `output/` 内的只读远程审计副本。

以下是 2026-12-11 更早运行版本的真实浏览器复验结果，不属于本轮 `7275a843` 的通过记录：

- 公开企业研究收到 **6 次实际模型响应**，实际型号为 `meta/muse-ember-1.1:free`；执行动态计划、真实搜索、原文读取和任务完成，生成在线报告。
- Tavily 专用服务 key 的实际后台用量观测为 **2**；读取了 [腾讯业务官网原文](https://www.tencent.com/index.php/zh-cn/business.html)，记录时间为 `2026-12-11T08:45:09+00:00`（北京时间 16:45:09），不把搜索摘要当作原文。
- 公共研究追问收到 **2 次同型号实际响应**，复用 `S1` 已读原文并明确标为会话缓存；不宣称追问重新访问了该网页。
- 从真实报告在浏览器生成并下载 PDF 与 DOCX，导出审查通过。
- Tavily 后台为 **2 / 1000**，Free Researcher、Pay-as-you-go 关闭且额度用尽停止。此为后台设置与用量核对，不是耗尽额度测试。OpenRouter 专用 key 界面显示 **$0.000**，两条当日 Muse 免费请求日志显示 **$0.00**；这些界面金额有显示精度与舍入，不能宣称已经精确核实所有请求的账单为零。

本地资料真实验收中，第一次请求遇到 HTTP 429，未取得模型响应；一次后续尝试发生会话重建，其最终结果未知。新会话上传两行 CSV 后收到 `recursive/flint-v1.1:free` 的一次实际响应，但状态为 `output_truncated`，没有报告。安全请求编号为 `gen-1796979153-053KBapgPeX321UTuNgR`。这些记录属于失败或未知结果，不能因为有响应或程序统计就计为 AI 分析完成。

`58f8c32` 修复发布后，首个本地请求仍遇上游 429；OpenRouter 的上游请求记录显示 Google Vertex 的 Muse 免费端点在 56 ms 返回限流，请求编号 `gen-1796979869-GfED0IyGorRBhNatl00r`。间隔后进行一次明确手动重试，取得 **1 次请求、1 次实际响应**，型号 `meta/muse-ember-1.1:free`，生成了有效报告：测试 CSV 的收入合计 300、成本合计 160，甲乙业务差额分别 50、90；明确是测试资料，不是企业事实，差额不直接称净利润。随后实际下载 `研究报告.md`。

本地继续追问再取得 **1 次请求、1 次同型号实际响应**，按要求用三句话说明甲乙差额 50/90、相差 40，以及不能直接当作净利润。后台重新核对 Tavily 仍为 **2 / 1000**，本地研究与追问没有新增搜索用量。此次实际模型分析与测试 CSV 的确定性程序统计分别记录，不用后者代替前者。

`58f8c32` 运行版本的补充公共复验首请求为 429；间隔后的手动重试记录为 **5 次模型请求、4 次实际响应**，实际型号 `meta/muse-ember-1.1:free`，最后仍为 429 且未生成报告。计划保持 pending、actions_done 为空，不能把模型响应称为完成研究，也不宣称本次已检索或读取原文；最终 Tavily 用量仍为 2 / 1000。当时停止继续重复请求，保留失败和输入。

**仍未通过或未完成：** 成功备用回答、真实请求超时后的切换、完整公共原文研究与新追问、本轮报告实际下载，以及全部模型请求的详细费用核对。实时进度和本地连接硬截止目前仅通过自动化验证。本轮完整离线回归及原地址部署已经完成，线上真实复验因 429/404 未取得模型回答；已核对的上游 429 不证明账户整体共享免费额度耗尽。历史成功不能替代本轮验收，也不保证免费池未来始终有可用端点、所有问题质量一致或无限额度。
