"""应用配置。

所有环境相关配置集中在此，通过环境变量 / `.env` 注入。
使用 pydantic-settings，禁止在代码里硬编码密钥。
"""
from __future__ import annotations

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """全局配置对象。字段名与环境变量同名（大小写不敏感）。"""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # --- 基础信息 ---
    app_name: str = "CrossBorder AI Backend"
    app_env: str = "development"
    app_version: str = "0.1.0"
    debug: bool = False

    # --- 数据库（MySQL 8 / SQLAlchemy 2 同步驱动 pymysql）---
    database_url: str = (
        "mysql+pymysql://crossborder:crossborder@mysql:3306/crossborder"
        "?charset=utf8mb4"
    )
    db_pool_size: int = 5
    db_max_overflow: int = 10
    db_pool_recycle: int = 1800

    # --- Redis ---
    redis_url: str = "redis://redis:6379/0"

    # --- Celery ---
    # 默认复用 Redis 作为 broker / result backend，可用单独的 URL 覆盖。
    celery_broker_url: str | None = None
    celery_result_backend: str | None = None

    # --- 健康检查 ---
    health_check_timeout: float = 2.0

    # --- 台湾站 PII 合规（P2-002）---
    # 买家 PII 保留天数（自采集/订单完成起）；到期删除或去标识化。
    pii_retention_days: int = 90
    # 到期处理模式：deidentify（永久去标识化）或 purge（清除）。
    pii_cleanup_mode: str = "deidentify"
    pii_cleanup_batch_size: int = 500
    # 生产禁用开关：默认 False（禁用自动清理）。必须同时设置
    # PII_CLEANUP_ENABLED=true 与 PII_LEGAL_ACK=<法务确认凭据> 才启用自动清理。
    pii_cleanup_enabled: bool = False
    pii_legal_ack: str | None = None

    # --- PII 数据主体请求（DSR）受控导出/删除（P2.6-003 SEC-P2）---
    # confirm_token 有效期（发起时至二次确认，默认 5 分钟）。
    pii_dsr_confirm_token_ttl_seconds: int = 300
    # 导出下载链接有效期（≤15 分钟，硬上限；非永久公开 URL）。
    pii_dsr_download_ttl_seconds: int = 900
    # 导出文件临时存放目录（留空则使用系统临时目录）；执行后/下载后清理。
    pii_dsr_export_dir: str | None = None
    # 限流（按 organization_id+user_id 固定窗口）：窗口内允许的最大请求数（<=0 关闭）。
    pii_dsr_rate_limit_per_window: int = 30
    pii_dsr_rate_limit_window_seconds: int = 60

    # --- 平台级应用凭证（Partner ID/Key，由平台统一；不要求卖家提供）---
    # 与店铺 Token 分离；仅服务端内部使用，不进日志/响应。
    shopee_partner_id: str | None = Field(default=None, repr=False)
    shopee_partner_key: str | None = Field(default=None, repr=False)
    # P2.8：Shopee 客户端配置（统一走 pydantic .env 源，工厂读取时 settings 优先、os.environ 兜底）
    shopee_client_mode: str | None = None            # mock | live（缺省按环境：生产 live/非生产 mock）
    shopee_api_environment: str | None = None        # sandbox | production
    shopee_region: str | None = None                 # SG / CN / TW ...
    shopee_timeout_seconds: float | None = None      # 请求超时（秒）

    # --- Token 自动刷新（P2.6-002-05）---
    token_refresh_enabled: bool = False
    token_refresh_skew_seconds: int = 300
    token_refresh_lock_ttl_seconds: int = 60
    token_refresh_backoff_base_seconds: int = 30
    token_refresh_backoff_max_seconds: int = 3600
    token_refresh_batch_size: int = 100
    token_refresh_state_ttl_seconds: int = 604800

    # --- 安全 / 加密（必须由环境变量注入，不硬编码；repr 隐藏值防日志泄漏）---
    # 平台 Token 对称加密主密钥（Fernet key 或任意口令，内部会规范化）。
    credential_encryption_key: str | None = Field(default=None, repr=False)
    # 旧密钥（逗号分隔）：密钥轮换期间用于解密历史密文（MultiFernet）。
    credential_encryption_old_keys: str | None = Field(default=None, repr=False)
    # 当前主密钥版本号（与模型 encryption_key_version 配合，轮换时递增）。
    credential_key_version: int = 1
    # 激活码 Hash 的 pepper（HMAC 密钥）；缺失时拒绝进行 Hash 计算。
    license_code_pepper: str | None = Field(default=None, repr=False)
    # 是否在进程启动时严格校验关键密钥（缺失即拒绝启动，fail-closed）。
    security_config_strict: bool = True

    # --- 认证 / 多租户（P1-003）---
    # 认证开关；关闭时受保护路由统一 401（不会放行）。
    auth_enabled: bool = True
    # JWT HS256 共享密钥（服务端可信来源）；缺失则拒绝启动/受保护请求 401（fail-closed）。
    auth_jwt_secret: str | None = Field(default=None, repr=False)
    auth_jwt_algorithm: str = "HS256"
    # 可选的签发者 / 受众校验。
    auth_jwt_issuer: str | None = None
    auth_jwt_audience: str | None = None
    # 时钟偏移容忍（秒）。
    auth_leeway_seconds: int = 30
    # SEC-1 成员实时校验缓存（若启用，须短 TTL ≤30s 且可失效；默认关闭=每次实时查库）。
    membership_cache_enabled: bool = False
    membership_cache_ttl_seconds: int = 30

    # --- P2.7-001 多租户身份：设备配对 / 设备凭证 / 用户级 JWT ---
    # 配对码 HMAC pepper（必填；缺失→生成/兑换 fail-closed，启动期拒绝启动）。
    pairing_code_pepper: str | None = Field(default=None, repr=False)
    # 设备凭证 HMAC pepper（必填；缺失→配对 fail-closed，启动期拒绝启动）。
    device_credential_pepper: str | None = Field(default=None, repr=False)
    # 配对码 TTL（秒，≤600；超界会被夹取）。
    pairing_code_ttl_seconds: int = 300
    # 配对码兑换失败尝试上限（超限锁定 + 审计）。
    pairing_code_max_attempts: int = 5
    # 设备凭证有效期（天）。
    device_credential_ttl_days: int = 90
    # 用户级 JWT 有效期（秒；MCP 默认 900）。
    mcp_user_token_ttl_seconds: int = 900
    # 用户级 JWT 受众（MCP 换发时使用）。
    mcp_user_token_aud: str = "mcp-backend"
    # 身份端点限流（生成码 / 换 token / 配对）：窗口内允许的最大请求数（<=0 关闭）。
    identity_rate_limit_per_window: int = 30
    identity_rate_limit_window_seconds: int = 60

    # --- P2.9-05 同步引擎加固（状态机 / 分布式锁 / 超时回收 / 断点续传）---
    # 多 worker 互斥锁后端：memory（进程内，默认）| redis（多实例共享 SET NX PX）。
    sync_lock_backend: str = "memory"
    # 锁 TTL（秒）：须大于单次同步 wall-clock timeout(默认 540)，进程崩溃后到期可被重新获取。
    sync_lock_ttl_seconds: int = 600
    # PENDING/RUNNING 超时回收阈值（秒）：均须 > 锁 TTL，避免误回收仍在持锁执行的任务。
    sync_stale_running_seconds: int = 3600
    sync_stale_pending_seconds: int = 3600
    # 心跳间隔（秒）：执行中周期刷新 heartbeat_at，供长时间任务存活观测。
    sync_heartbeat_interval_seconds: int = 30

    # --- P2.9-05 L4 登出令牌策略（jti 撤销黑名单）---
    # 访问令牌撤销存储后端：memory（进程内，默认）| redis（多实例共享，TTL=令牌剩余寿命）。
    token_revocation_backend: str = "memory"
    # 登出时是否立即撤销当前访问令牌（jti 黑名单，直到其 exp）；改密/重置仍经 auth_epoch 全量失效。
    web_logout_revoke_access_token: bool = True

    # --- P2.8-01 Web 身份生产化（注册/登录/组织/成员/设备）---
    # Web 用户访问令牌受众（与 AUTH_JWT_AUDIENCE 允许列表需一致，见 accepted_audiences）。
    web_token_aud: str = "web"
    # Web 访问令牌有效期（秒）。
    web_access_token_ttl_seconds: int = 900
    # 刷新令牌有效期（秒，默认 14 天）；一次性、轮换、可撤销。
    refresh_token_ttl_seconds: int = 1209600
    # 邀请令牌有效期（秒，默认 24h）；一次性、仅存 Hash。
    invite_ttl_seconds: int = 86400
    # 邀请令牌兑换失败尝试上限（超限作废 + 审计）。
    invite_max_attempts: int = 10
    # 密码重置令牌有效期（秒，默认 15 分钟）；一次性、仅存 Hash。
    password_reset_token_ttl_seconds: int = 900
    # 密码最小长度。
    password_min_length: int = 8
    # 登录失败上限与锁定时长（达到上限后锁定至 locked_until）。
    login_max_failed_attempts: int = 5
    login_lockout_seconds: int = 900
    # 登录/邀请/配对限流（窗口内允许最大请求数；<=0 关闭）。fail-closed：限流器故障即拒绝。
    auth_rate_limit_per_window: int = 10
    auth_rate_limit_window_seconds: int = 60
    # 限流后端：memory（进程内，默认）| redis（与 infra Redis 对接，故障 fail-closed）。
    auth_rate_limit_backend: str = "memory"
    # 注册模式：invite（邀请制，默认）| open（开放注册并建个人组织）。
    registration_mode: str = "invite"
    # 非生产环境在密码重置请求响应中回传 reset_token（便于无邮件基础设施时端到端测试）。
    # 生产环境必须为 false（默认 true 仅用于本地 dev/test；生产 .env 设为 false）。
    password_reset_return_token: bool = False
    # 邀请/刷新/重置令牌的 HMAC pepper；缺省回退 DEVICE_CREDENTIAL_PEPPER（启动期必填）。
    auth_token_pepper: str | None = Field(default=None, repr=False)

    # --- P2.10-01 统一 LLM Provider 抽象层 ---
    # 全局 AI 开关（默认关闭；关闭时 AI 调用 fail-closed，不影响既有只读业务）。
    llm_enabled: bool = False
    # 默认 provider 名称与类型：openai_compatible | deepseek | custom | mock（默认 mock，生产禁 mock）。
    llm_default_provider_name: str = "default"
    llm_provider_type: str = "mock"
    # endpoint / 模型名**全部由配置提供，代码不写死**（如 OpenAI=https://api.openai.com/v1, DeepSeek=https://api.deepseek.com/v1）。
    llm_base_url: str | None = None
    llm_model: str | None = None
    # API Key（明文仅内存；repr=False 防日志泄漏；生产由密钥管理系统注入，缺失 fail-closed）。
    llm_api_key: str | None = Field(default=None, repr=False)
    # 调用参数（超时/最大 token/温度/重试上限/退避/结构化格式）。
    llm_timeout_seconds: float = 30.0
    llm_max_tokens: int = 1024
    llm_temperature: float = 0.2
    llm_max_retries: int = 2
    llm_retry_backoff_seconds: float = 0.5
    llm_response_format: str = "text"  # text | json_object
    # 成本估算单价（美元/1K tokens）与成本上限（单次请求 / 按组织累计；None=不限）。
    llm_input_cost_per_1k_usd: float = 0.0
    llm_output_cost_per_1k_usd: float = 0.0
    llm_max_cost_usd_per_request: float | None = None
    llm_max_cost_usd_per_org: float | None = None
    # 多 provider 配置（JSON 数组；每项含 name/provider_type/base_url/model/api_key_env 等）。
    # 省略则退化为单个默认 provider（上面字段）。模型名/端点/参数全配置化，禁写死。
    llm_providers: str | None = None
    # 生产环境是否允许 Mock（默认禁止，fail-closed）。
    llm_allow_mock_in_production: bool = False

    # --- P2.11-03 LLM 成本台账 & 配额后端（SEC-M-03）---
    # 是否启用组织级成本台账（MySQL 持久化 + 原子配额）。关闭则沿用旧内存台账。
    llm_cost_ledger_enabled: bool = False
    # 配额后端：memory（进程内，仅单实例/测试）| redis（原子配额，生产强制）。
    # SEC-M-03：APP_ENV=production 时强制 redis；Redis 不可用则启动/构建 fail-closed
    # （禁止静默降级到进程内单例，见 app.ai.cost_ledger.build_cost_ledger / validate_quota_backend）。
    llm_quota_backend: str = "memory"
    # 组织级日/月成本配额（USD；None=不限）。超额在调用前拒绝（reserve 上界）。
    llm_daily_cost_quota_usd: float | None = None
    llm_monthly_cost_quota_usd: float | None = None
    # 配额周期时区（跨日/跨月按请求发起时刻的本地时区归属）。
    llm_cost_quota_timezone: str = "Asia/Shanghai"
    # 成本告警阈值（占比，逗号分隔；默认 0.70,0.85,0.95,1.00）。
    llm_cost_alert_thresholds: str | None = None
    # --- P2.10-11 AI 安全与数据保护（纵深加固）---
    # 单次 LLM 调用输入字符上限（prompt 总字符数；超限 fail-closed，防 prompt 膨胀/成本放大/超上下文）。
    llm_max_input_chars: int = 8000
    # Agent 自然语言消息字符上限（API + runtime 双重校验；超限 400/422）。
    agent_max_message_chars: int = 4000
    # AI 端点（Agent/分析/报告/建议生成）按 (org,user) 频率限制；0/负数=关闭。
    ai_rate_limit_per_window: int = 60
    ai_rate_limit_window_seconds: int = 60
    # 组织 LLM 累计成本告警阈值（美元；达到即发送结构化告警，不阻断）。None=不告警。
    ai_org_cost_alert_usd: float | None = None
    # REV-AI-03：LLM Provider 为部署级全局配置；管理（test/enabled）仅平台管理员（逗号分隔 user_id）
    ai_platform_admin_user_ids: str = ""

    # --- P2.11-07 可观测性：结构化日志 / 指标 / 健康检查 / 告警 ---
    # 日志格式：text（默认，兼容既有）| json（单行 JSON 结构化，含 request_id/trace/org/...）。
    log_format: str = "text"
    # 显式日志级别；None 时由 main.py 按 DEBUG 开关决定。
    log_level: str | None = None
    # 指标端点开关（关闭时 /metrics 返回 404）。
    metrics_enabled: bool = True
    # 采集业务同步新鲜度指标（/metrics?business=1 时按需查库；默认不在每次抓取时查库）。
    metrics_collect_business: bool = False
    # 告警渠道（逗号分隔）：log | webhook | none。默认仅落地结构化日志（security.alert）。
    alert_channels: str = "log"
    # Webhook 告警通道（channel 含 webhook 时使用）。
    alert_webhook_url: str | None = None
    alert_webhook_timeout_seconds: float = 2.0
    # 告警阈值：HTTP 5xx 比例（0-1）与最小样本数；达到即告警。
    alert_http_5xx_rate_threshold: float = 0.05
    alert_http_5xx_rate_min_requests: int = 20
    # Celery 队列积压阈值（单队列长度）与长任务阈值（秒）。
    alert_celery_queue_backlog_threshold: int = 100
    alert_celery_long_task_seconds: int = 300
    # Worker 心跳 / Beat 心跳：Beat 通过 Redis 心跳键探测；超过阈值未刷新即判定缺失。
    alert_worker_missing_enabled: bool = True
    alert_beat_missing_seconds: int = 300
    beat_heartbeat_key: str = "cb:beat:heartbeat"
    beat_heartbeat_ttl_seconds: int = 300
    # 同步失败阈值（失败任务数达到即告警）与同步新鲜度告警阈值（秒）。
    alert_sync_failure_threshold: int = 1
    alert_sync_staleness_seconds: int = 21600
    # LLM 失败率（0-1）与最小样本数；配额拒绝数阈值。
    alert_llm_failure_rate_threshold: float = 0.2
    alert_llm_failure_min_requests: int = 5
    alert_llm_quota_denied_threshold: int = 1
    # 备份失败告警开关。
    alert_backup_failure_enabled: bool = True

    @property
    def accepted_audiences(self) -> list[str] | None:
        """JWT 校验允许的受众集合（逗号分隔）；空表示不校验（向后兼容）。"""
        raw = (self.auth_jwt_audience or "").strip()
        if not raw:
            return None
        return [a.strip() for a in raw.split(",") if a.strip()]

    @property
    def broker_url(self) -> str:
        return self.celery_broker_url or self.redis_url

    @property
    def result_backend(self) -> str:
        return self.celery_result_backend or self.redis_url


@lru_cache
def get_settings() -> Settings:
    """进程级单例配置，避免重复解析环境变量。"""
    return Settings()
