"""P2.11-03 组织级 LLM 成本台账（Redis 原子配额 + MySQL 持久化 + request_id 防重复计费）。

## 组件

- ``LLMUsageLedgerEntry``（MySQL 表 ``llm_usage_ledger``）：**append-only 持久化台账**，
  每次 LLM 调用的用量/成本/来源/状态落库；``(organization_id, request_id)`` 唯一 —— **防重复计费**。
- ``QuotaStore``（协议）+ ``InMemoryQuotaStore`` + ``RedisQuotaStore``：**Redis 原子配额**
  （预检 / 占用 reserve / 结算 settle / 回滚 rollback）。
- ``CostLedger``：编排「原子预检 → 调用 → 结算/回滚 → 阈值告警」，封装 MySQL + Redis。

## 原子配额（Redis，单位 micro-USD，整数避免浮点误差）

- 键：``llmq:{org}:d:{YYYY-MM-DD}:used``（日）/ ``llmq:{org}:m:{YYYY-MM}:used``（月）；
  预留占位 ``llmq:{org}:resv:{request_id}``（TTL 兜底，防进程崩溃泄漏）。
- **预检/占用 reserve（Lua 原子）**：若已有同 request_id 预留 → 幂等返回已占用；
  否则若 ``used+est > day_limit`` 或 ``> month_limit`` 则**拒绝并把原因返回**；否则
  ``INCRBY`` 日/月计数并写入预留键（=预估最坏成本，作**上界**）。
- **结算 settle（Lua 原子）**：``INCRBY(actual - est)`` 调整日/月计数到**真实成本**，删除预留键；
  无预留则幂等空操作（防重复调整）。
- **回滚 rollback（Lua 原子）**：``INCRBY(-est)`` 归还预留，删除预留键。

## 防重复计费（MySQL 是权威）

``(organization_id, request_id)`` 唯一约束 + 结算前按 (org, request_id) 查重：
重复请求返回既有记录、**不再调整 Redis 配额**（避免多计）。Redis settle 本身也幂等（删预留键）。

## 告警阈值（70 / 85 / 95 / 100%）

结算后按日/月用量占比跨阈值时，经 ``app.core.alerting.emit_alert`` 发送结构化告警（secret-safe），
并用 Redis 记录「已告警到的最高档」避免重复刷屏。

## 跨日 / 跨月配额

配额按「请求发起时刻」的本地时区（默认 ``Asia/Shanghai``，可配 ``LLM_COST_QUOTA_TIMEZONE``）
计算 ``day_key`` / ``month_key``；同一 request 的 reserve 与 settle 复用同一组 period key
（进程内 ``_pending`` 记录），因此跨零点/跨月时按**发起日/发起月**归属，不泄漏到新周期。

## 与 Provider 真实 Usage 区分

台账每条记录 ``prompt_tokens / completion_tokens / total_tokens`` 分列存储，并标注
``usage_source``：``provider``（供应商返回的真实 usage）/ ``estimated``（本地估算，如 Mock）/
``none``（无用量）。绝不把估算当真实 usage。

**真实 Redis / MySQL 未在本机运行 → 分布式真跑 / 真库持久化 = NOT VERIFIED**；单测覆盖
InMemory 配额 + SQLite 持久化的完整语义与命令契约。
"""
from __future__ import annotations

import os
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Protocol
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import (
    BigInteger,
    DateTime,
    Float,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.core.alerting import emit_alert
from app.db.base import Base
from app.db.types import BigIntPK

#: 1 USD = 1_000_000 micro-USD（配额计数用整数，避免浮点累计误差）。
MICRO_PER_USD = 1_000_000

#: 默认告警阈值（占比）。命中即告警；生产可配 ``LLM_COST_ALERT_THRESHOLDS`` 覆盖。
DEFAULT_ALERT_THRESHOLDS: tuple[float, ...] = (0.70, 0.85, 0.95, 1.00)

_MAX_MICRO_CAP = 10**17  # 上限保护（防止异常超大额度溢出）


class LLMQuotaBackendError(RuntimeError):
    """LLM 配额后端不可用/不合规（SEC-M-03）。

    生产（APP_ENV=production）要求 ``LLM_QUOTA_BACKEND=redis`` 且 Redis 可用：
    - 配置为非 redis（memory 等）→ 拒绝；
    - Redis 客户端不可用/连接失败 → 拒绝（fail-closed）。
    该异常**不打印密钥明文**，仅报告配置项名与类型。
    """


# --------------------------------------------------------------------------- #
# 配置读取（未声明字段时回退环境变量，避免与 core/config.py 归属冲突）
# --------------------------------------------------------------------------- #
def _cfg(name: str, default):
    from app.core.config import get_settings

    s = get_settings()
    if hasattr(s, name):
        return getattr(s, name)
    return os.environ.get(name.upper(), default)


def _cfg_float(name: str) -> float | None:
    raw = _cfg(name, None)
    if raw is None or str(raw).strip() == "":
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def _cfg_timezone() -> str:
    return str(_cfg("llm_cost_quota_timezone", "Asia/Shanghai") or "Asia/Shanghai")


def _normalized_env() -> str:
    return str(_cfg("app_env", "development") or "development").strip().lower()


def is_production_env() -> bool:
    """当前是否为生产环境（APP_ENV=production|prod）。"""
    return _normalized_env() in ("production", "prod")


def _cfg_thresholds() -> tuple[float, ...]:
    raw = _cfg("llm_cost_alert_thresholds", None)
    if raw is None or str(raw).strip() == "":
        return DEFAULT_ALERT_THRESHOLDS
    out: list[float] = []
    for item in str(raw).replace(";", ",").split(","):
        item = item.strip().rstrip("%")
        if not item:
            continue
        try:
            value = float(item)
        except ValueError:
            continue
        if value > 1.0:  # 允许传入 70 / 85 形式
            value = value / 100.0
        if 0.0 < value <= 1.0:
            out.append(round(value, 4))
    return tuple(sorted(set(out))) or DEFAULT_ALERT_THRESHOLDS


def period_keys(now: datetime | None = None, *, tz: str | None = None) -> tuple[str, str]:
    """返回本地时区下的 ``(day_key, month_key)``（``YYYY-MM-DD`` / ``YYYY-MM``）。"""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    tz_name = tz or _cfg_timezone()
    try:
        local = now.astimezone(ZoneInfo(tz_name))
    except (ZoneInfoNotFoundError, ValueError, KeyError):
        local = now.astimezone(timezone.utc)
    return local.strftime("%Y-%m-%d"), local.strftime("%Y-%m")


def to_micro(usd: float) -> int:
    """USD -> micro-USD 整数（四舍五入）。"""
    try:
        value = Decimal(str(usd)) * MICRO_PER_USD
    except Exception:  # noqa: BLE001
        return 0
    return max(0, int(value.to_integral_value()))


def from_micro(micro: int) -> float:
    """micro-USD -> USD float（展示用）。"""
    return round(int(micro) / MICRO_PER_USD, 8)


# --------------------------------------------------------------------------- #
# MySQL 持久化台账模型（append-only）
# --------------------------------------------------------------------------- #
class LLMUsageLedgerEntry(Base):
    """一次 LLM 调用的持久化成本台账记录。

    ``(organization_id, request_id)`` 唯一 —— request_id 防重复计费。
    不建 organization FK，避免跨模块 metadata 耦合（org 存在性由 API 层保证）；
    仅保留索引用于按组织/周期聚合。
    """

    __tablename__ = "llm_usage_ledger"
    __table_args__ = (
        UniqueConstraint(
            "organization_id", "request_id", name="uq_llm_usage_ledger_org_request"
        ),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    organization_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    request_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    provider: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    model: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    prompt_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # 成本：micro-USD 为权威整数；cost_usd 为展示浮点（二者一致）。
    cost_micro_usd: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    usage_source: Mapped[str] = mapped_column(String(16), nullable=False, default="provider")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="success")
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    latency_ms: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    quota_day: Mapped[str] = mapped_column(String(16), nullable=False, default="")
    quota_month: Mapped[str] = mapped_column(String(7), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )


# --------------------------------------------------------------------------- #
# 配额存储：预检 / 占用 / 结算 / 回滚
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class QuotaReservation:
    """预检/占用结果。``reason``: None=通过；day_limit/month_limit=超额；already_reserved=幂等。"""

    allowed: bool
    used_day_micro: int
    used_month_micro: int
    day_limit_micro: int | None
    month_limit_micro: int | None
    reason: str | None = None
    already_reserved: bool = False


@dataclass(frozen=True)
class QuotaStatus:
    used_day_micro: int
    used_month_micro: int
    day_limit_micro: int | None
    month_limit_micro: int | None
    day_key: str
    month_key: str

    def to_dict(self) -> dict:
        def pct(used: int, limit: int | None) -> float | None:
            if not limit or limit <= 0:
                return None
            return round(used / limit, 6)

        return {
            "day": {
                "key": self.day_key,
                "used_usd": from_micro(self.used_day_micro),
                "limit_usd": None if self.day_limit_micro is None else from_micro(self.day_limit_micro),
                "used_percent": pct(self.used_day_micro, self.day_limit_micro),
            },
            "month": {
                "key": self.month_key,
                "used_usd": from_micro(self.used_month_micro),
                "limit_usd": None if self.month_limit_micro is None else from_micro(self.month_limit_micro),
                "used_percent": pct(self.used_month_micro, self.month_limit_micro),
            },
        }


class QuotaStore(Protocol):
    def reserve(
        self,
        organization_id: int,
        request_id: str,
        est_micro: int,
        day_limit_micro: int | None,
        month_limit_micro: int | None,
        *,
        day_key: str,
        month_key: str,
        ttl_seconds: int = 3600,
    ) -> QuotaReservation: ...

    def settle(
        self, organization_id: int, request_id: str, actual_micro: int, *, day_key: str, month_key: str
    ) -> int: ...

    def rollback(self, organization_id: int, request_id: str, *, day_key: str, month_key: str) -> int: ...

    def usage(self, organization_id: int, *, day_key: str, month_key: str) -> tuple[int, int]: ...

    def get_alert_level(self, organization_id: int, period: str, period_key: str) -> int: ...

    def set_alert_level(self, organization_id: int, period: str, period_key: str, level: int, ttl: int = 40 * 86400) -> None: ...


class InMemoryQuotaStore:
    """进程内配额存储（线程安全）。仅单实例/单测；生产用 Redis。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._used: dict[tuple[int, str, str], int] = {}
        self._resv: dict[tuple[int, str], int] = {}
        self._alert: dict[tuple[int, str, str], int] = {}

    def _ukey(self, org: int, period: str, key: str) -> tuple[int, str, str]:
        return (int(org), period, key)

    def reserve(self, organization_id, request_id, est_micro, day_limit_micro, month_limit_micro, *, day_key, month_key, ttl_seconds=3600):
        org = int(organization_id)
        est = max(0, int(est_micro))
        with self._lock:
            if (org, request_id) in self._resv:
                d = self._used.get(self._ukey(org, "d", day_key), 0)
                m = self._used.get(self._ukey(org, "m", month_key), 0)
                return QuotaReservation(True, d, m, day_limit_micro, month_limit_micro, "already_reserved", True)
            d = self._used.get(self._ukey(org, "d", day_key), 0)
            m = self._used.get(self._ukey(org, "m", month_key), 0)
            if day_limit_micro is not None and day_limit_micro > 0 and d + est > day_limit_micro:
                return QuotaReservation(False, d, m, day_limit_micro, month_limit_micro, "day_limit")
            if month_limit_micro is not None and month_limit_micro > 0 and m + est > month_limit_micro:
                return QuotaReservation(False, d, m, day_limit_micro, month_limit_micro, "month_limit")
            self._used[self._ukey(org, "d", day_key)] = d + est
            self._used[self._ukey(org, "m", month_key)] = m + est
            self._resv[(org, request_id)] = est
            return QuotaReservation(True, d + est, m + est, day_limit_micro, month_limit_micro, None)

    def settle(self, organization_id, request_id, actual_micro, *, day_key, month_key):
        org = int(organization_id)
        with self._lock:
            est = self._resv.pop((org, request_id), None)
            if est is None:
                return 0
            delta = int(actual_micro) - int(est)
            self._used[self._ukey(org, "d", day_key)] = self._used.get(self._ukey(org, "d", day_key), 0) + delta
            self._used[self._ukey(org, "m", month_key)] = self._used.get(self._ukey(org, "m", month_key), 0) + delta
            return delta

    def rollback(self, organization_id, request_id, *, day_key, month_key):
        org = int(organization_id)
        with self._lock:
            est = self._resv.pop((org, request_id), None)
            if est is None:
                return 0
            self._used[self._ukey(org, "d", day_key)] = self._used.get(self._ukey(org, "d", day_key), 0) - est
            self._used[self._ukey(org, "m", month_key)] = self._used.get(self._ukey(org, "m", month_key), 0) - est
            return est

    def usage(self, organization_id, *, day_key, month_key):
        org = int(organization_id)
        with self._lock:
            return (
                self._used.get(self._ukey(org, "d", day_key), 0),
                self._used.get(self._ukey(org, "m", month_key), 0),
            )

    def get_alert_level(self, organization_id, period, period_key):
        with self._lock:
            return self._alert.get(self._ukey(int(organization_id), period, period_key), 0)

    def set_alert_level(self, organization_id, period, period_key, level, ttl=40 * 86400):
        with self._lock:
            self._alert[self._ukey(int(organization_id), period, period_key)] = int(level)

    def reset(self) -> None:
        with self._lock:
            self._used.clear()
            self._resv.clear()
            self._alert.clear()


#: Redis Lua：预检/占用（日+月原子；request_id 幂等）。
_RESERVE_LUA = """
-- REA:quota_reserve
local est = tonumber(ARGV[1])
local ttl = tonumber(ARGV[2])
local day_limit = tonumber(ARGV[3])
local month_limit = tonumber(ARGV[4])
local resv = redis.call('GET', KEYS[3])
local used_day = tonumber(redis.call('GET', KEYS[1]) or '0')
local used_month = tonumber(redis.call('GET', KEYS[2]) or '0')
if resv then
  return {2, used_day, used_month}
end
if day_limit >= 0 and used_day + est > day_limit then
  return {0, used_day, used_month}
end
if month_limit >= 0 and used_month + est > month_limit then
  return {0, used_day, used_month}
end
redis.call('INCRBY', KEYS[1], est)
redis.call('INCRBY', KEYS[2], est)
redis.call('SET', KEYS[3], est, 'EX', ttl)
return {1, used_day + est, used_month + est}
"""

#: Redis Lua：结算（est -> actual；删预留；幂等）。
_SETTLE_LUA = """
-- REA:quota_settle
local est = tonumber(redis.call('GET', KEYS[3]))
if not est then
  return {0, 0}
end
local delta = tonumber(ARGV[1]) - est
redis.call('INCRBY', KEYS[1], delta)
redis.call('INCRBY', KEYS[2], delta)
redis.call('DEL', KEYS[3])
return {1, delta}
"""

_ROLLBACK_LUA = """
-- REA:quota_rollback
local est = tonumber(redis.call('GET', KEYS[3]))
if not est then
  return {0, 0}
end
redis.call('INCRBY', KEYS[1], -est)
redis.call('INCRBY', KEYS[2], -est)
redis.call('DEL', KEYS[3])
return {1, est}
"""


class RedisQuotaStore:
    """Redis 原子配额存储（Lua 原子）。真实 Redis 未验证 → NOT VERIFIED。"""

    def __init__(self, redis_client) -> None:  # noqa: ANN001
        self.redis = redis_client

    @staticmethod
    def _k(org: int, period: str, key: str, suffix: str) -> str:
        return f"llmq:{int(org)}:{period}:{key}:{suffix}"

    def reserve(self, organization_id, request_id, est_micro, day_limit_micro, month_limit_micro, *, day_key, month_key, ttl_seconds=3600):
        org = int(organization_id)
        kd = self._k(org, "d", day_key, "used")
        km = self._k(org, "m", month_key, "used")
        kr = f"llmq:{org}:resv:{request_id}"
        dl = -1 if day_limit_micro is None else int(day_limit_micro)
        ml = -1 if month_limit_micro is None else int(month_limit_micro)
        raw = self.redis.eval(_RESERVE_LUA, 3, kd, km, kr, int(est_micro), int(ttl_seconds), dl, ml)
        status = int(raw[0])
        used_day = int(raw[1])
        used_month = int(raw[2])
        if status == 2:
            return QuotaReservation(True, used_day, used_month, day_limit_micro, month_limit_micro, "already_reserved", True)
        if status == 0:
            # 判定超额周期：比较日/月
            reason = "day_limit"
            if day_limit_micro is None or (month_limit_micro is not None and used_month + int(est_micro) > int(month_limit_micro)):
                reason = "month_limit"
            return QuotaReservation(False, used_day, used_month, day_limit_micro, month_limit_micro, reason)
        return QuotaReservation(True, used_day, used_month, day_limit_micro, month_limit_micro, None)

    def settle(self, organization_id, request_id, actual_micro, *, day_key, month_key):
        org = int(organization_id)
        kd = self._k(org, "d", day_key, "used")
        km = self._k(org, "m", month_key, "used")
        kr = f"llmq:{org}:resv:{request_id}"
        raw = self.redis.eval(_SETTLE_LUA, 3, kd, km, kr, int(actual_micro))
        return int(raw[1]) if int(raw[0]) == 1 else 0

    def rollback(self, organization_id, request_id, *, day_key, month_key):
        org = int(organization_id)
        kd = self._k(org, "d", day_key, "used")
        km = self._k(org, "m", month_key, "used")
        kr = f"llmq:{org}:resv:{request_id}"
        raw = self.redis.eval(_ROLLBACK_LUA, 3, kd, km, kr)
        return int(raw[1]) if int(raw[0]) == 1 else 0

    def usage(self, organization_id, *, day_key, month_key):
        org = int(organization_id)
        d = int(self.redis.get(self._k(org, "d", day_key, "used")) or 0)
        m = int(self.redis.get(self._k(org, "m", month_key, "used")) or 0)
        return d, m

    def get_alert_level(self, organization_id, period, period_key):
        v = self.redis.get(f"llmq:{int(organization_id)}:{period}:{period_key}:alert")
        return int(v) if v else 0

    def set_alert_level(self, organization_id, period, period_key, level, ttl=40 * 86400):
        self.redis.set(f"llmq:{int(organization_id)}:{period}:{period_key}:alert", int(level), ex=int(ttl))


# --------------------------------------------------------------------------- #
# 台账编排
# --------------------------------------------------------------------------- #
@dataclass
class Reservation:
    """一次请求的预留句柄（供结算/回滚带准确 period key）。"""

    allowed: bool
    request_id: str
    organization_id: int
    est_micro: int
    day_key: str
    month_key: str
    reason: str | None = None

    @property
    def est_usd(self) -> float:
        return from_micro(self.est_micro)


@dataclass
class AlertEvent:
    period: str  # day | month
    percent: float
    threshold: float
    used_micro: int
    limit_micro: int


class CostLedger:
    """组织级 LLM 成本台账（MySQL 持久化 + Redis 原子配额 + 阈值告警）。

    典型用法::

        led = CostLedger(session, quota_store=InMemoryQuotaStore(),
                         day_limit_usd=5.0, month_limit_usd=100.0)
        res = led.reserve(org_id, request_id, est_cost_usd=0.01)
        if not res.allowed:
            raise ...  # 配额超限
        try:
            ...  # 调 LLM
        except Exception:
            led.rollback(res); raise
        led.settle(res, actual_cost_usd=0.008, provider=..., model=...,
                   prompt_tokens=..., completion_tokens=..., total_tokens=...,
                   usage_source="provider")
    """

    def __init__(
        self,
        session: Session,
        *,
        quota_store: QuotaStore | None = None,
        day_limit_usd: float | None = None,
        month_limit_usd: float | None = None,
        alert_thresholds: tuple[float, ...] | None = None,
        timezone_name: str | None = None,
        autocommit: bool = True,
        alert_sink=emit_alert,
    ) -> None:
        self.session = session
        self.quota = quota_store or InMemoryQuotaStore()
        self.day_limit_micro = None if day_limit_usd is None else to_micro(day_limit_usd)
        self.month_limit_micro = None if month_limit_usd is None else to_micro(month_limit_usd)
        self.alert_thresholds = tuple(alert_thresholds) if alert_thresholds else _cfg_thresholds()
        self.timezone_name = timezone_name or _cfg_timezone()
        self.autocommit = autocommit
        self._alert_sink = alert_sink
        self._pending: dict[tuple[int, str], tuple[str, str, int]] = {}

    # --- 预检 / 占用 ---
    def reserve(
        self,
        organization_id: int,
        request_id: str | None,
        est_cost_usd: float,
        *,
        now: datetime | None = None,
    ) -> Reservation:
        org = int(organization_id)
        rid = request_id or f"req_{uuid.uuid4().hex}"
        day_key, month_key = period_keys(now, tz=self.timezone_name)
        est_micro = min(_MAX_MICRO_CAP, to_micro(est_cost_usd))
        resv = self.quota.reserve(
            org, rid, est_micro, self.day_limit_micro, self.month_limit_micro,
            day_key=day_key, month_key=month_key,
        )
        if resv.allowed:
            self._pending[(org, rid)] = (day_key, month_key, est_micro)
        return Reservation(
            allowed=resv.allowed, request_id=rid, organization_id=org,
            est_micro=est_micro, day_key=day_key, month_key=month_key, reason=resv.reason,
        )

    # --- 结算 ---
    def settle(
        self,
        reservation: Reservation,
        *,
        actual_cost_usd: float,
        provider: str,
        model: str,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        total_tokens: int = 0,
        usage_source: str = "provider",
        latency_ms: float = 0.0,
        status: str = "success",
        error_code: str | None = None,
        now: datetime | None = None,
    ) -> LLMUsageLedgerEntry:
        org = reservation.organization_id
        rid = reservation.request_id
        day_key, month_key, est_micro = self._pending.pop(
            (org, rid), (reservation.day_key, reservation.month_key, reservation.est_micro)
        )
        actual_micro = min(_MAX_MICRO_CAP, to_micro(actual_cost_usd))
        # 1) 防重复：MySQL 已存在则幂等返回（释放本次可能新占的预留，避免额度泄漏）
        existing = self._find_entry(org, rid)
        if existing is not None:
            try:
                self.quota.rollback(org, rid, day_key=day_key, month_key=month_key)
            except Exception:  # noqa: BLE001
                pass
            return existing
        # 2) 结算配额（est -> actual；幂等，无预留则空操作）
        try:
            self.quota.settle(org, rid, actual_micro, day_key=day_key, month_key=month_key)
        except Exception as exc:  # noqa: BLE001 - Redis 故障不阻断 MySQL 记账（额度最终以 DB 为准）
            emit_alert(
                "llm_cost_quota_settle_error",
                severity="error",
                organization_id=org,
                detail={"reason": type(exc).__name__},
            )
        # 3) 持久化台账（唯一约束防重复）
        entry = LLMUsageLedgerEntry(
            organization_id=org,
            request_id=rid,
            provider=str(provider or ""),
            model=str(model or ""),
            prompt_tokens=max(0, int(prompt_tokens)),
            completion_tokens=max(0, int(completion_tokens)),
            total_tokens=max(0, int(total_tokens)),
            cost_micro_usd=actual_micro,
            cost_usd=from_micro(actual_micro),
            usage_source=str(usage_source or "provider"),
            status=str(status or "success"),
            error_code=error_code,
            latency_ms=float(latency_ms or 0.0),
            quota_day=day_key,
            quota_month=month_key,
        )
        try:
            self.session.add(entry)
            if self.autocommit:
                self.session.commit()
            else:
                self.session.flush()
        except IntegrityError:
            self.session.rollback()
            existing = self._find_entry(org, rid)
            if existing is not None:
                return existing
            raise
        # 4) 阈值告警（70/85/95/100%）
        self._maybe_alert(org, day_key, month_key)
        return entry

    # --- 回滚 ---
    def rollback(
        self,
        reservation: Reservation,
        *,
        provider: str = "",
        model: str = "",
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        total_tokens: int = 0,
        usage_source: str = "none",
        latency_ms: float = 0.0,
        error_code: str | None = None,
        record_error_entry: bool = True,
        now: datetime | None = None,
    ) -> int:
        org = reservation.organization_id
        rid = reservation.request_id
        day_key, month_key, _est = self._pending.pop(
            (org, rid), (reservation.day_key, reservation.month_key, reservation.est_micro)
        )
        released = 0
        try:
            released = self.quota.rollback(org, rid, day_key=day_key, month_key=month_key)
        except Exception as exc:  # noqa: BLE001
            emit_alert(
                "llm_cost_quota_rollback_error",
                severity="error",
                organization_id=org,
                detail={"reason": type(exc).__name__},
            )
        if record_error_entry and self._find_entry(org, rid) is None:
            entry = LLMUsageLedgerEntry(
                organization_id=org,
                request_id=rid,
                provider=str(provider or ""),
                model=str(model or ""),
                prompt_tokens=max(0, int(prompt_tokens)),
                completion_tokens=max(0, int(completion_tokens)),
                total_tokens=max(0, int(total_tokens)),
                cost_micro_usd=0,  # 失败调用不计费
                cost_usd=0.0,
                usage_source=str(usage_source or "none"),
                status="error",
                error_code=error_code,
                latency_ms=float(latency_ms or 0.0),
                quota_day=day_key,
                quota_month=month_key,
            )
            try:
                self.session.add(entry)
                if self.autocommit:
                    self.session.commit()
                else:
                    self.session.flush()
            except IntegrityError:
                self.session.rollback()
        return int(released)

    # --- 查询 ---
    def _find_entry(self, organization_id: int, request_id: str) -> LLMUsageLedgerEntry | None:
        return (
            self.session.query(LLMUsageLedgerEntry)
            .filter(
                LLMUsageLedgerEntry.organization_id == int(organization_id),
                LLMUsageLedgerEntry.request_id == str(request_id),
            )
            .one_or_none()
        )

    def quota_status(self, organization_id: int, *, now: datetime | None = None) -> QuotaStatus:
        org = int(organization_id)
        day_key, month_key = period_keys(now, tz=self.timezone_name)
        used_day, used_month = self.quota.usage(org, day_key=day_key, month_key=month_key)
        return QuotaStatus(
            used_day_micro=int(used_day),
            used_month_micro=int(used_month),
            day_limit_micro=self.day_limit_micro,
            month_limit_micro=self.month_limit_micro,
            day_key=day_key,
            month_key=month_key,
        )

    def summary(self, organization_id: int, *, day_key: str | None = None, month_key: str | None = None) -> dict:
        """从 MySQL 台账聚合（权威账本）：总成本/tokens/调用数/按 usage_source 与 provider 细分。"""
        org = int(organization_id)
        q = self.session.query(LLMUsageLedgerEntry).filter(
            LLMUsageLedgerEntry.organization_id == org
        )
        if day_key:
            q = q.filter(LLMUsageLedgerEntry.quota_day == day_key)
        if month_key:
            q = q.filter(LLMUsageLedgerEntry.quota_month == month_key)
        rows = q.all()
        return self._aggregate(rows)

    @staticmethod
    def _aggregate(rows: list[LLMUsageLedgerEntry]) -> dict:
        summary = {
            "calls": 0,
            "success_calls": 0,
            "error_calls": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "cost_usd": 0.0,
            "cost_micro_usd": 0,
            "by_usage_source": {},
            "by_provider": {},
        }
        for r in rows:
            summary["calls"] += 1
            if r.status == "success":
                summary["success_calls"] += 1
            else:
                summary["error_calls"] += 1
            summary["prompt_tokens"] += int(r.prompt_tokens)
            summary["completion_tokens"] += int(r.completion_tokens)
            summary["total_tokens"] += int(r.total_tokens)
            summary["cost_micro_usd"] += int(r.cost_micro_usd)
            src = summary["by_usage_source"].setdefault(
                r.usage_source, {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "cost_usd": 0.0}
            )
            src["calls"] += 1
            src["prompt_tokens"] += int(r.prompt_tokens)
            src["completion_tokens"] += int(r.completion_tokens)
            src["cost_usd"] = round(src["cost_usd"] + float(r.cost_usd), 8)
            prov = summary["by_provider"].setdefault(
                r.provider, {"calls": 0, "total_tokens": 0, "cost_usd": 0.0}
            )
            prov["calls"] += 1
            prov["total_tokens"] += int(r.total_tokens)
            prov["cost_usd"] = round(prov["cost_usd"] + float(r.cost_usd), 8)
        summary["cost_usd"] = round(from_micro(summary["cost_micro_usd"]), 8)
        return summary

    # --- 阈值告警 ---
    def _maybe_alert(self, organization_id: int, day_key: str, month_key: str) -> list[AlertEvent]:
        events: list[AlertEvent] = []
        org = int(organization_id)
        try:
            used_day, used_month = self.quota.usage(org, day_key=day_key, month_key=month_key)
        except Exception:  # noqa: BLE001
            return events
        checks = [
            ("day", day_key, int(used_day), self.day_limit_micro),
            ("month", month_key, int(used_month), self.month_limit_micro),
        ]
        for period, pkey, used, limit in checks:
            if limit is None or limit <= 0:
                continue
            percent = used / limit
            crossed = [t for t in self.alert_thresholds if percent + 1e-9 >= t]
            if not crossed:
                continue
            highest = max(crossed)
            level = int(round(highest * 100))
            try:
                last = int(self.quota.get_alert_level(org, period, pkey) or 0)
            except Exception:  # noqa: BLE001
                last = 0
            if level <= last:
                continue
            try:
                self.quota.set_alert_level(org, period, pkey, level)
            except Exception:  # noqa: BLE001
                pass
            event = AlertEvent(
                period=period,
                percent=round(percent, 4),
                threshold=highest,
                used_micro=used,
                limit_micro=limit,
            )
            events.append(event)
            try:
                self._alert_sink(
                    "llm_cost_threshold",
                    severity="warning" if highest < 0.95 else "error",
                    organization_id=org,
                    detail={
                        "period": period,
                        "period_key": pkey,
                        "threshold": int(round(highest * 100)),
                        "used_usd": from_micro(used),
                        "limit_usd": from_micro(limit),
                        "used_percent": round(percent, 4),
                    },
                )
            except Exception:  # noqa: BLE001 - 告警失败不阻断
                pass
        return events


# --------------------------------------------------------------------------- #
# 工厂：按配置构建（默认关闭；未启用则返回 None，调用方走旧内存台账）
# --------------------------------------------------------------------------- #
def is_cost_ledger_enabled() -> bool:
    raw = _cfg("llm_cost_ledger_enabled", False)
    if isinstance(raw, bool):
        return raw
    return str(raw).strip().lower() in ("1", "true", "yes", "on")


def _resolve_quota_backend() -> str:
    backend = str(_cfg("llm_quota_backend", "") or "").strip().lower()
    if not backend:
        backend = str(_cfg("rate_limit_backend", "memory") or "memory").strip().lower()
    return backend


def validate_quota_backend(settings=None) -> str:
    """生产 fail-closed 校验：LLM 配额后端必须是 redis（SEC-M-03）。

    - 非生产：直接返回解析到的后端名（可为 memory）。
    - 生产且启用成本台账：``LLM_QUOTA_BACKEND`` 非 redis → 抛 ``LLMQuotaBackendError``。
    - 生产但未启用成本台账：不阻断（不涉及配额），仅返回后端名。

    供启动期（``app.main`` lifespan）调用，避免生产误用进程内单例配额。
    绝不打印任何密钥明文。
    """
    if settings is not None:
        env = str(getattr(settings, "app_env", "") or "").strip().lower()
        production = env in ("production", "prod")
        enabled = bool(getattr(settings, "llm_cost_ledger_enabled", False))
        backend = str(getattr(settings, "llm_quota_backend", "") or "").strip().lower()
    else:
        production = is_production_env()
        enabled = is_cost_ledger_enabled()
        backend = _resolve_quota_backend()

    if production and enabled and backend != "redis":
        raise LLMQuotaBackendError(
            "生产环境 LLM_QUOTA_BACKEND 必须为 redis（当前="
            f"{backend or '未配置'}）；禁止进程内配额，fail-closed"
        )
    return backend


def build_cost_ledger(
    session: Session, *, quota_store: QuotaStore | None = None, autocommit: bool = True
) -> CostLedger | None:
    """按配置构建 CostLedger；``LLM_COST_LEDGER_ENABLED`` 未开启时返回 None。

    SEC-M-03 fail-closed（生产）：
    - ``LLM_QUOTA_BACKEND`` 非 redis → 抛 ``LLMQuotaBackendError``（禁止进程内单例配额）；
    - 配置 redis 但客户端不可用/连接失败 → 抛 ``LLMQuotaBackendError``（不静默降级）。
    非生产保持原行为（memory 允许，redis 不可用则向上抛）。真实 Redis 真跑 = NOT VERIFIED。
    """
    if not is_cost_ledger_enabled():
        return None
    production = is_production_env()
    if quota_store is None:
        backend = _resolve_quota_backend()
        if production and backend != "redis":
            raise LLMQuotaBackendError(
                "生产环境 LLM_QUOTA_BACKEND 必须为 redis（当前="
                f"{backend or '未配置'}）；禁止进程内配额，fail-closed"
            )
        if backend == "redis":
            from app.redis_client import get_redis

            try:
                client = get_redis()
            except Exception as exc:  # noqa: BLE001 - 生产 fail-closed，不泄露细节
                raise LLMQuotaBackendError(
                    f"LLM 配额 Redis 不可用（{type(exc).__name__}）；fail-closed"
                ) from exc
            quota_store = RedisQuotaStore(client)
        else:
            quota_store = InMemoryQuotaStore()
    return CostLedger(
        session,
        quota_store=quota_store,
        day_limit_usd=_cfg_float("llm_daily_cost_quota_usd"),
        month_limit_usd=_cfg_float("llm_monthly_cost_quota_usd"),
        autocommit=autocommit,
    )


__all__ = [
    "MICRO_PER_USD",
    "DEFAULT_ALERT_THRESHOLDS",
    "LLMUsageLedgerEntry",
    "LLMQuotaBackendError",
    "QuotaReservation",
    "QuotaStatus",
    "QuotaStore",
    "InMemoryQuotaStore",
    "RedisQuotaStore",
    "Reservation",
    "AlertEvent",
    "CostLedger",
    "period_keys",
    "to_micro",
    "from_micro",
    "is_cost_ledger_enabled",
    "is_production_env",
    "validate_quota_backend",
    "build_cost_ledger",
]
