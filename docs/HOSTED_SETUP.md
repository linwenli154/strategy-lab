> 内部兼容维护说明：本文针对旧 `STRATEGY_HOSTED` 付费托管路径，不是当前双模块前台的配置入口。当前后台专用配置是 `STRATEGY_FREE_AI`，见 [FREE_MODELS.md](FREE_MODELS.md)。普通访客不填写密钥；旧付费托管的持久预算要求仍保留，不因新路径而取消。

# 平台限额研究：服务端配置与验证

更新日期：2026-12-11。托管代码已实现；没有填写真实服务凭据、完成维护者授权与实际连接验证时，**平台限额研究默认关闭**。快速体验、个人模型及本地计算不因此关闭。自动测试中的模拟凭据和模拟验证记录不是实际验证证据。

## 工作方式

个人模式使用访问者当前会话的密钥；托管模式只读取服务端 `STRATEGY_HOSTED` 配置，不读取其他私人凭据，也不把托管密钥交给浏览器、Session State 项目、报告或日志。普通访问者在托管开放后不需要填写密钥，但仍须同意将问题和公开证据发给所选服务；上传数据的摘要另行授权。

每一次模型或搜索 HTTP 调用先向外部 Redis REST 服务执行一个 Lua `EVAL`，在同一个原子操作内检查并预留：

- 全站每日和每月请求数量、费用预留额度；按 `Asia/Shanghai` 划分自然日/月。
- 单访客滚动一分钟频率及当日请求数。
- 全局在途请求租约数量。
- 稳定请求编号的幂等记录；相同编号不再外发或重复计费。

原子 Lua 与普通 REST pipeline 不同：后者只减少网络往返，不能保护读后判断再写入的并发操作。实现依据 [Upstash REST API](https://upstash.com/docs/redis/features/restapi)、[Upstash Lua 原子操作说明](https://upstash.com/blog/lua-scripting-on-upstash-redis-atomic-operations-over-http) 和 [Redis Lua 文档](https://redis.io/docs/latest/develop/programmability/eval-intro/)。

预算数据库须独立于 Streamlit 临时磁盘，启用持久化且不淘汰预算记录。不要用 Session State、内存字典或临时 SQLite 替代。数据库不可访问、记录异常、验证账本丢失时拒绝托管请求。首次账本只由维护者验证命令初始化；用户访问不会自动重建或清零预算。

调用结束时释放并发租约。进程异常退出后租约会过期，**请求数与费用预留不自动退还**，因为超时或报错的请求也可能已在服务商计费。单次输入字节数、输出 token、推理 token 上限和请求超时由服务端再次限制。

费用预留不是实时账单：维护者须按选定模型、最大输入/输出和搜索计费设置保守的单次预留，并在模型及搜索供应商账户开启可用的硬上限。应用无法保证未知价格不会超过估算；无法确认硬上限或可靠预算时不要开放匿名付费调用。匿名访客标识也不等于防滥用身份认证，换会话可能重获访客额度；全站预算仍在外部数据库累计，不随会话重置。

## 一次性配置

1. 在选定服务商官方控制台创建专用 API 密钥、选定可用模型，并配置账户/密钥硬额度。现有服务商入口由 `provider_catalog.py` 提供；不要将聊天会员或免费试用等同于免费 API。
2. 在 [Tavily 控制台](https://app.tavily.com/) 创建专用搜索密钥并核对额度限制。模型和搜索分别计费。
3. 建立独立的 Redis REST 数据库（例如 [Upstash 控制台](https://console.upstash.com/)），取得 REST 根地址及具有 `GET`、`SET`、`EVAL`、Hash、ZSET、过期操作权限的令牌。确认持久化、非淘汰策略；数据库服务可能另行收费。不要更改已有预算库或命名空间来规避额度。
4. 生成仅服务端使用的随机签名密钥，至少32字符。可在维护者自己的终端执行 `python -c "import secrets; print(secrets.token_urlsafe(48))"`，直接复制到 Secrets；不要发到聊天、截图或仓库。
5. 打开原 Streamlit 应用的 **Settings → Secrets**，保存下面的专用配置表。保留原网址、仓库、`main` 和 `app.py`。本地开发时相同表可放在已忽略的 `.streamlit/secrets.toml`；不要提交该文件。

```toml
[STRATEGY_HOSTED]
enabled = false
owner_authorized = false
provider_hard_limit_confirmed = false
redis_noeviction_confirmed = false

provider = "DeepSeek"
model = "" # 填官方控制台当前可用模型；空值不会开放
endpoint = "" # 自定义/地域/工作区接口按官方资料填写；不是任意转发地址
region = ""
native_tools = false # 默认验证结构化调度；只有文档及实测允许时开启原生工具
model_api_key = "" # 仅在 Secrets 中填写
search_api_key = "" # 仅在 Secrets 中填写
redis_rest_url = "" # HTTPS REST 根地址，无查询参数
redis_rest_token = "" # 仅在 Secrets 中填写
signing_key = "" # 仅在 Secrets 中填写，至少32字符
verification_record = "" # 维护者验证命令成功后产生，不能手填true

namespace = "strategy-lab-hosted"
daily_request_limit = 100
monthly_request_limit = 1000
daily_budget_usd = 2.0
monthly_budget_usd = 20.0
model_reserve_usd = 0.10
search_reserve_usd = 0.02
research_budget_usd = 0.50
visitor_requests_per_minute = 10
visitor_requests_per_day = 40
max_concurrent_requests = 2
timeout = 40
lease_seconds = 180 # 至少比timeout多30秒；过期不退费用
max_input_bytes = 128000
max_tokens = 3000
max_tools = 12
max_rounds = 2
max_model_calls = 16
verification_valid_hours = 24 # 允许1至168小时；到期自动关闭托管
```

上述限额仅为配置示例，不是价格保证或开放授权。维护者在实际设定服务商硬额度、检查预算库，并明确同意使用这些凭据与预算后，才能将对应的 `owner_authorized`、`provider_hard_limit_confirmed`、`redis_noeviction_confirmed` 设为 `true`。**先保持 `enabled = false`。**

可选服务端环境变量只有 `STRATEGY_HOSTED_CONFIG`，内容为上述表对应的 JSON 对象；存在时优先于 Streamlit Secrets。不会自动读取 `OPENAI_API_KEY` 或其他历史私人密钥。通过部署平台的安全环境变量管理界面配置，不在命令行参数、URL或聊天中粘贴 JSON 秘密。

## 实际验证并开放

在能访问供应商及外部预算库的受控运行环境中，使用同一份专用配置执行：

```bash
python hosted.py verify --authorize
```

兼容写法：`python hosted.py --verify --authorize-paid-probes`。没有 `--authorize` 时不发起测试。

命令执行一次普通模型响应测试、一次最小工具/结构化动作测试、一次 Tavily 搜索，所有调用也经过全局预算并可能收费；失败不自动追加请求或改用其他模型。模型须返回有效动作，搜索须返回可用公开来源，之后才输出包含 HMAC 签名的 `verification_record`。输出不含密钥。

把输出的 `verification_record` 复制到同一份服务端配置，最后将 `enabled` 改为 `true`。只切换这个开关不影响签名。凭据、模型、地域/端点、输入输出上限、预算或其他受保护配置变化会使签名失效；签名到期也会关闭托管，需明确授权后重新验证。缺少任意条件时，首页会显示“未开放”及原因，不会伪装成连接成功。

验证命令成功只证明最近一次模型响应、动作格式、搜索响应和外部预算路径可用，**不等于四川长虹真实企业研究端到端验收通过**。开放后仍需按 `docs/ACCEPTANCE_2_2.md` 的真实研究清单核对原文、计算、报告与追问，并保存脱敏记录。

维护者随时可设 `enabled = false` 停止新请求；已经发出的请求不能撤销费用。额度用完时只读状态会显示剩余额度和不可用原因，不能依靠刷新或重新登录恢复全局额度。数据来源被拒、供应商403或本机 VPN 的 Streamlit 认证问题也不能通过关闭 SSRF、证书或权限检查解决。

## 集成接口与测试边界

- `hosted_status()`：只返回可公开状态、原因、模型名、验证时间和全局剩余额度。可供前端显示，不含密钥。
- `get_hosted_runtime()`：每个执行步骤重新读取服务端配置，返回仅后端使用的对象；**不要保存到 Session State、项目或日志**。`runtime.config` 是不含密钥的配置。
- `guarded_model(runtime, visitor_id, request_id)`、`guarded_search(...)`：返回原模型/搜索接口。所有 `decide`、`chat`、连接测试都必须通过这些适配器，不能另外使用裸适配器绕过预算。
- `visitor_id` 使用稳定的服务端访客标识；`request_id` 使用稳定研究编号与模型/工具节点编号。同一节点重跑保持编号，人为确认的新重试使用新编号。不要把问题正文、上传文件或原始 IP 写入编号。

单研究本地预算与外部全局预算同时生效：前者控制研究规模，后者保护整个应用账户。后台没有真实凭据时继续通过模拟测试开发；只可报告模拟/单元测试通过。

```bash
python -m pip install 'fakeredis[lua]>=2.23,<3'
python -m pytest -q tests/test_hosted_v22.py
```

测试通过 fakeredis 的 Lua 解释器执行实际 Lua 脚本，覆盖并发、重复请求、日/月额度、访客限制、租约、故障关闭、无退款、签名过期及配置变更。它是模拟外部预算库的测试，不是实际 Redis 云账户或真实 AI 验证。本轮环境未发现可运行的 `redis-server`；运行时不需要安装 fakeredis。
