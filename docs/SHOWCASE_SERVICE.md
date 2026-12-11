# 限时展示服务维护说明

更新日期：2026-12-11。适用实现：`showcase_service.py`，通过原应用的 `auto_service.py` 选择服务，保留原部署地址和「AI 研究 / 本地研究」两个入口。

**当前状态：限时付费服务已启用，当前长虹档案的真实研究、连续追问与数据更新后解读已跑通。** 首次 GPT 报告的轻微措辞问题已在上下文追问中明确更正。等值单位更新保持全部 59 项计算不变；更新后的首次引用失败修复后，原站 Chrome 同一会话以一次 `openai/gpt-4.1-mini` 请求完成版本 2 解读、引用存在性检查通过，并实际下载最新 Markdown。最新运行提交 **`5bd5a55c7de3b1a48dcd6622f12c5833af63724f`** 已发布且引用修复文件哈希核对一致。完整本地自动化 **661 passed in 15.71s**。

用户已授权首次付款含税费及手续费不超过 **USD 7**、本次展示模型调用不超过 **USD 2**，且不开自动充值。2026-12-11 启用前已在供应商页面核实购买 **USD 5 credits**、当时余额 **USD 4.98**、自动充值关闭；专用 key 总限额 **USD 1.80**、当时显示历史用量为零。最终刷新显示该 key 累计用量 **USD 0.018，占 1.8000 美元的 1.0%**，最近使用时间显示 Dec 11 10:30 PM；这是界面显示精度，不是精确全账单结论。此前四次请求后的 USD 0.014 是历史快照。原工作区 BYOK-only routing 关闭，Alibaba Cloud Int. 与 OpenAI 均显示 Not configured。

首次实际调用获得 Qwen 一次响应，`is_byok=false` 核验通过，但存在集团与子公司范围混同，内容质量未通过，失败记录保留。之后改为 **GPT-4.1 mini 主用、Qwen 备用**，GPT 首轮、追问与更新解读最终成功；更新首次失败记录仍保留。本轮总计 **5 次物理请求：Qwen 1 次、GPT 4 次**，预算保守预留 **USD 0.25**，活动最多剩 **35** 个请求名额，不等于 35 份报告。真实请求中的小额费用与预留金额分开记。两个型号分别响应不等于已验证故障后的自动备用成功；一次有界引用修正分支仅通过回归替身验证，本次成功更新回答未触发该分支。当前验收使用既有档案，不含重新联网抓取公告。原账本只初始化一次，现为 `enabled=true`、`initialize_ledger=false`，不改活动 ID、不重建账本、不恢复已消耗额度。

普通用户只输入问题或上传资料，不需要注册供应商，也没有模型密钥输入入口。模型和免费搜索凭据只由维护者在原 Streamlit 应用的 **Settings → Secrets** 管理；不放进 GitHub、下载报告、聊天、截图或发布包。

## 预算与截止时间

| 项目 | 本次实现约束 |
| --- | --- |
| 应用保守预留总额 | USD **2.00**，本活动不循环恢复 |
| 每个实际模型 HTTP 请求 | 原子预留 USD **0.05**；成功、失败、超时均不退预留 |
| 活动模型请求总数 | 最多 **40** 次，含失败请求、主用和备用 |
| 单个研究 run | 最多 **12** 次实际模型请求 |
| 单次逻辑模型调用 | 最多主用一次、备用一次；两次分别扣预留 |
| 并发 | 当前实例最多 **1** 个本地付费模型请求 |
| 输入与输出 | 完整实际序列化请求不超过 **60,000 UTF-8 字节**；最多 **2,000 输出 tokens** |
| 等待预算 | 单次逻辑调用最多 **50 秒**，每个型号最多 **25 秒**，并受现有研究任务取消与等待期限约束 |
| 供应商 key 限额 | 不高于 USD **1.80**，不循环重置；包含 BYOK 用量，或满足下述明确确认的平台余额专用条件 |
| 活动截止 | **2026-12-12 23:59:59，Asia/Shanghai**，对应 `2026-12-12T15:59:59Z`；代码不接受晚于此时刻的配置 |

预留金额与实际账单不同。例如，一次主用失败再换备用，会保留 USD 0.10 的预算预留，并不表示供应商实际收取了 USD 0.10。未知费用不会伪装成零；实际响应中有有效费用才记录实际费用。发生费用超过单次预留、负数或无效费用等异常时，账本持久标记暂停。

**40 次请求不是 40 份报告。** 一份完整研究通常需要多次规划、检索、计算和报告请求；追问也消耗模型请求。当前传输层不承诺「每访客 5 份完整研究 / 20 次追问」这种尚未独立实现的业务次数限制。

复用已有 key 时，**USD 1.80 是该 key 的总限额，包含历史用量，不是再增加 USD 1.80**。程序在每次模型请求前查询当前 key，要求额度不是无限、上限不高于 1.80、`limit_reset=null`，且剩余额度足够本次 USD 0.05 预留。历史用量较高可能使本次活动提前停止。

默认仍要求 `include_byok_in_limit=true`。已有 key 的界面未提供此选项时，只允许在维护者实际确认工作区没有可用于这两个提供商的 BYOK 凭据后，显式设置 **`platform_only_billing_confirmed=true`**，兼容供应商返回的布尔 `include_byok_in_limit=false`。这一模式每次请求前都要求 `/key` 的 `byok_usage`、`byok_usage_daily`、`byok_usage_weekly`、`byok_usage_monthly` 四项存在、数值有效且均为零；缺失、无效或非零时不发送模型请求。完成响应还必须在 `usage.is_byok` 或 `openrouter_metadata.is_byok` 中明确表明非 BYOK，矛盾、缺失或不为布尔 `false` 时持久暂停服务，保留已经扣除的请求预留，不继续备用。实际费用异常同样暂停。[当前 key 字段](https://openrouter.ai/docs/api/api-reference/api-keys/get-current-api-key)、[响应计费字段](https://openrouter.ai/docs/api/api-reference/chat/create-a-chat-completion)。

**该声明是维护者核实过的工作区前提，不是请求参数能禁用 BYOK 的证明。** 过去 BYOK 用量为零也不能证明没有尚未使用的凭据；活动期间不得接入或启用 Alibaba/OpenAI BYOK。官方路由会优先使用工作区已配置的提供商凭据，`provider.order` / `only` 不能单独阻止它；目前未核实到官方支持请求级 `disable_byok` 等字段，因此不发送自行杜撰的参数。[BYOK 路由规则](https://openrouter.ai/docs/guides/overview/auth/byok)。

供应商 key 限额是额外保护，USD 0.20 的差额不是供应商对任何并发情形的绝对超额保证。服务商按实际请求结算，在途预算只适用于其文档所述账户范围。本地超时关闭连接也不能证明上游已经停止生成，因此每次已发请求的预留始终保留。[OpenRouter key 限额](https://openrouter.ai/docs/guides/best-practices/capping-shared-agent-keys)、[在途费用和预算限制](https://openrouter.ai/docs/api_reference/limits)。

## 型号、价格和资料处理

2026-12-11 只读核对的主备配置如下。每次调用仍读取官方目录复核价格与严格结构化输出能力；目录不可核验或没有合格型号时停止，不跳过检查。

| 顺序 | 模型 ID | 限定提供商 | 每百万输入 tokens | 每百万输出 tokens |
| --- | --- | --- | ---: | ---: |
| 主用 | `openai/gpt-4.1-mini` | `openai` | USD 0.40 | USD 1.60 |
| 备用 | `qwen/qwen3.5-flash-02-23` | `alibaba` | USD 0.065 | USD 0.26 |

请求同时固定提供商名单、价格上限、`data_collection=deny`、`require_parameters=true` 和 `allow_fallbacks=false`；由本应用最多进行一次明确型号切换。关闭供应商收费插件、网页搜索和图片输入，不借用供应商自动路由到其他付费型号。关闭思考的设置明确按 Qwen 模型 ID 应用，不依赖主备位置；GPT-4.1 mini 不传该设置。报告与研究动作继续执行现有严格格式校验，无效输出不执行工具、不伪造报告。更换主备顺序不改变活动账本绑定或此前预留。

以输入 **61,024 tokens**、输出 **2,000 tokens** 的保守估算举例，Qwen 约 USD **0.00448656**，GPT-4.1 mini 约 USD **0.02760960**。这里的输入估算来自 60,000 字节加包装余量，**字节数不是供应商提供的正式 token 数量**；以实际响应计费信息为准，不把这个估算单独当成账单证明。每次 USD 0.05 预留、目录价格限制、实际费用异常停用和供应商 key 限额共同约束风险。

两者核对时的官方端点声明均不将内容用于训练，但这不代表零留存：Alibaba 端点声明保留提示；普通 OpenAI 端点存在安全留存例外。不可把 `deny` 文案写成「上传资料绝不留存」。这些端点声明、目录价格和 `status=0` 都不是本应用已经完成真实调用的证据。[Qwen 官方端点](https://openrouter.ai/qwen/qwen3.5-flash-02-23/providers)、[GPT-4.1 mini 官方端点](https://openrouter.ai/openai/gpt-4.1-mini/providers)、[提供商路由参数](https://openrouter.ai/docs/guides/routing/provider-selection)。

## 充值与应用预算分开确认

OpenRouter 官方条款当前最低购买 **USD 5 credits**。Standard 银行卡充值手续费为 **5.5%、最低 USD 0.80**，因此首次最低付款通常为 **USD 5.80 税前**；税费、汇率及最终收款额以实际付款页面为准。手续费加在充值金额之上，不从购买的 credits 中扣除。账户若有旧的负余额，会先占用新增 credits。

**应用 USD 2 预留预算不等于银行卡只支付 USD 2。** 本次用户已明确批准首次付款总额不超过 USD 7，以及上述 USD 2 展示额度；购买的 USD 5 credits 和余额已核实，不能将 credits 数额当作含税最终支付金额。保持自动充值关闭；此次授权不扩展到追加充值、提高展示预算或延长活动。[OpenRouter 充值最低额条款](https://openrouter.ai/terms)、[充值手续费说明](https://openrouter.ai/docs/faq)。

## 完整配置示例

以下全部是配置示意，没有真实密钥。先保持关闭；授权和供应商后台限制落实后才修改对应布尔值。`ledger_id` 是本次活动的稳定标识，启用后不得通过换 ID 建立新账本来恢复额度。

```toml
[STRATEGY_SHOWCASE_AI]
enabled = false
initialize_ledger = false
owner_authorized = false
provider_limit_confirmed = false
single_instance_confirmed = false
# 仅在实际确认工作区没有适用 BYOK 凭据后设置 true；活动期间禁止接入 BYOK。
platform_only_billing_confirmed = false
ledger_id = "SHOWCASE_EVENT_ID"
expires_at = "2026-12-12T15:59:59Z"

# 推荐：本活动专用 key，供应商设置总限额不高于 USD 1.80。
use_existing_model_key = false
model_api_key = "REPLACE_WITH_OWNER_MANAGED_OPENROUTER_KEY"
```

只有维护者明确选择复用原后台模型 key 时，才设置 `use_existing_model_key=true`。此时服务只从 `STRATEGY_FREE_AI.model_api_key` 读取，忽略本段 `model_api_key`；仍须先把该 key 的供应商总限额设为不高于 USD 1.80，并核对历史用量、无循环重置，以及包含 BYOK 或满足上述平台余额专用条件。该 key 不应同时供其他应用、实例或手工请求使用。此模式不会从访客输入、环境变量或任意其他配置中寻找凭据。

公开 AI 研究继续使用原后台免费搜索。若原 Secrets 中已有 `[STRATEGY_FREE_AI]`，只核对原段，不重复创建段或删除已有字段：

```toml
[STRATEGY_FREE_AI]
# enabled 控制原免费模型路径；按既有部署保留其值。
enabled = false
model_api_key = "REPLACE_WITH_EXISTING_OWNER_MANAGED_MODEL_KEY_IF_USED"
search_api_key = "REPLACE_WITH_OWNER_MANAGED_TAVILY_KEY"
search_no_overage_confirmed = false
public_data_collection = "deny"
```

仅在 Tavily 后台确认 **Pay-as-you-go Off**、免费额度用完停止后，设置 `search_no_overage_confirmed=true`。展示模式只发送 basic 搜索，禁用自动升级、回答生成和原文返回；不为模型付费活动开启付费搜索。搜索未接通时，公开研究不可用，本地资料分析仍可具备请求条件。此确认字段是维护者对真实供应商配置的声明，不是程序已经查询到计费设置的证明。[Tavily 免费额度与计费规则](https://docs.tavily.com/documentation/api-credits)。

## 后台启用顺序

以下是初始化流程留档；当前原应用已经完成一次初始化并启用，维护更新时不得重新建立预算。

1. **本次具体金额授权已经取得。** 保持应用 USD 2 预留预算、40 个实际模型请求和 12 月 12 日截止，不扩大已经批准的范围。充值与余额核验情况见本页当前状态。
2. 在供应商后台落实专用 key 总限额 **不高于 USD 1.80**、不循环、自动充值关闭，并核对 BYOK 条件。现有 key 到期日 **2027-03-11** 不妨碍本次活动：供应商到期时间若存在，只需格式有效、含时区且尚未过期；应用自己的硬截止仍是 **2026-12-12 23:59:59 Asia/Shanghai**，并绑定账本。OpenRouter 现有 key 的到期日不能修改，不要求为此重建 key。[现有 key 到期限制](https://learn.openrouter.ai/courses/first-request/create-an-api-key)。
3. 确认只有原 Streamlit **一个活动实例**使用此 key 和此账本。保留原应用地址，不复制部署。仅在授权和设置确实落实后，将三个确认字段改为 `true`。
4. 在 Secrets 中保存 **`enabled=false`、`initialize_ledger=true`**。刷新原应用，页面会出现「限时展示维护」，点击 **「建立本次展示预算记录」**。该按钮只创建当前实例预算文件，不发送模型请求，也不能启用付费服务。
5. 确认页面显示预算记录已建立；已有账本不会覆盖或重新初始化。然后回到 Secrets 改为 **`initialize_ledger=false`、`enabled=true`**。普通访客流程不显示密钥输入，后续请求会先执行供应商 key 和模型目录核验。
6. 启用后，在已批准预算内分别做真实公开研究、本地资料报告、追问和主备验证，记录实际型号、请求 ID、调用次数、报告、来源和费用。未通过前，保留「配置已具备条件，真实调用尚待验收」状态；不要用本地测试替身结果替代。

设置 `enabled=true` 后，如果额度不足、配置错误、账本损坏或活动过期，服务直接停止，不自动换回其他路径绕过展示预算。主动将 `enabled=false` 后，应用才按原免费服务配置运行。停止付费调用不删除已有项目和报告。

## SQLite 账本边界与故障处理

账本位于项目私有运行目录 `.strategy_runtime/showcase/<ledger_id>.sqlite3`。必须在发布包、Git 提交和下载附件中排除整个 `.strategy_runtime`。它只记录签名预算流水、哈希访客和 run 标识、型号及预留，不保存原始问题、上传资料或模型密钥。

普通状态查询和研究请求只以 **`mode=rw`** 打开已有数据库，绝不会因文件缺失自动创建。初始化只在维护者明确设置关闭服务并打开初始化开关后，由页面按钮执行一次；已经存在的文件即使损坏也不覆盖。运行时检查账本 ID、配置绑定、签名、连续流水、预留总数和金额，发现不一致即停止。

SQLite 文件可跨当前实例的正常进程重启保留，但 **Streamlit 实例迁移、容器替换或磁盘丢失可能丢文件**。此时预期结果是停用，而不是把额度恢复为零。不能删除损坏文件后重建来继续消费；须先核对供应商实际用量与所有未知请求，再由维护者另行处理。

这不是 Redis 或其他跨实例共享账本，也不是灾备保证：

- **禁止多实例同时使用同一活动配置、相同或复制的 SQLite 文件。** 单实例确认必须符合实际部署，不是为了让页面可用而随便勾选。
- **禁止恢复整个旧的有效账本快照来恢复额度。** HMAC 可以发现字段、计数和流水被改坏，但无法仅靠同一份本地文件发现完整有效快照被回滚。
- 进程中断留下活动预留时，服务保守阻止后续请求，不自动按超时释放。正常 HTTP 结束可以释放本地并发占位，但预留金额永远不退。已经到达供应商的生成仍可能继续。
- 修改模型 key、活动 ID 或到期时间可能使原账本绑定失效。不要通过重新初始化来绕过失败；先停止服务并核对账单。

因此，「USD 2」首先是此单实例活动账本的保守预留上限，必须连同不复制、不回滚、价格限制、供应商专用 key 限额和实际部署条件一起理解。不得宣称本地 SQLite 已提供跨实例共享预算或所有供应商结算情形下的数学零超额保证。

## 验证记录口径

新服务的自动化测试使用真实本地 SQLite 文件、并发事务和明确的合成模型响应，验证默认关闭、排他初始化、缺失不重建、签名和流水异常停用、40 次全局限制、12 次 run 限制、失败不退款、主备最多两次、取消阻止备用、账户限流不盲切和密钥不导出。它们不证明真实 API 已连接或研究结论可靠。

可执行针对性验证：

```text
python -m pytest -q tests/test_showcase_service.py tests/test_auto_service.py tests/test_request_deadlines.py
```

这组针对性测试最近记录为 **154 passed in 2.75s**，覆盖现有较晚到期 key、活动硬截止不延长、平台余额专用声明、四项 BYOK 用量核验、响应计费来源异常持久停用、备用前重复核验，以及 GPT 主用/Qwen 备用各自价格与思考设置、切换后旧预留不重置。完整当前回归为 **661 passed in 15.71s**，引用修复相关测试为 **86 passed in 4.54s**。历史针对性 152、101 项以及完整 648 项保留为各自版本记录；均不包含真实收费模型调用。真实研究、追问与更新通过范围，以及 Qwen 质量失败、更新首次引用失败见当前状态，完整细目见 [长虹案例验收](ACCEPTANCE_CHANGHONG.md)。
