"""P2.10-08 定时日报 / 周报 Service（只读；时区/开关/历史/重试/幂等/重新生成/人工触发/数据截止）。

能力：

- ``generate``：按 ``report_type``（daily/weekly）+ 时区计算周期，聚合总览与商品/订单/库存分析，
  产出结构化报告；**数据截止 = 最近一次成功同步时间**；**无成功同步 -> 状态 STALE（不伪造）**。
- ``regenerate``：对既有报告**重新生成**（``trigger=REGENERATE``，``version`` 递增，保留历史）。
- ``list_reports`` / ``get_report``：历史（租户隔离）。
- ``update_schedule`` / ``get_schedules``：日报/周报**开关 + 时区 + 时刻**配置（每 org/store/类型一条）。
- ``run_due``：调度器扫描——按各自时区判断是否到点且本周期尚未生成 -> 生成（Celery 定时调用）。

幂等：``(organization_id, idempotency_key)`` 唯一；同一周期+数据截止重复生成返回既有报告（不重复）。
重试：生成失败写 ``FAILED``+``error_code``；再次生成复用同一行 ``attempt+1`` 重试。

时区说明：优先使用 ``zoneinfo``（IANA，含 DST）；本机若无 tzdata 则退化为**固定偏移**映射
（不处理 DST，生产建议安装 tzdata 以获得准确 DST 行为，见文档限制）。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone, tzinfo
from typing import Any, Callable

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.analytics.service import AnalysisService
from app.models.enums import ReportStatus, ReportTrigger, ReportType
from app.models.operation_report import OperationReport, ReportSchedule
from app.security.tenant import TenantContext
from app.services.agent_tools import _sum_overview, validate_store
from app.services.business_stats import BusinessStatsService

DEFAULT_TIMEZONE = "Asia/Shanghai"
_ANALYSIS_TYPES = ("product", "order", "inventory")

# 无 tzdata 时的固定偏移回退（单位：小时；不含 DST）。跨时区业务请在部署环境安装 tzdata。
_FIXED_OFFSETS: dict[str, float] = {
    "UTC": 0.0, "Etc/UTC": 0.0, "GMT": 0.0,
    "Asia/Shanghai": 8.0, "Asia/Hong_Kong": 8.0, "Asia/Taipei": 8.0,
    "Asia/Singapore": 8.0, "Asia/Macau": 8.0, "Asia/Kuala_Lumpur": 8.0,
    "Asia/Tokyo": 9.0, "Asia/Seoul": 9.0,
    "Asia/Bangkok": 7.0, "Asia/Jakarta": 7.0, "Asia/Ho_Chi_Minh": 7.0,
    "Asia/Kolkata": 5.5, "Asia/Dubai": 4.0,
    "Europe/London": 0.0, "Europe/Paris": 1.0, "Europe/Berlin": 1.0,
    "America/New_York": -5.0, "America/Chicago": -6.0,
    "America/Denver": -7.0, "America/Los_Angeles": -8.0,
}


class OperationReportError(RuntimeError):
    """报告生成失败（error_code 记录到报告行后抛出，供上层重试/告警）。"""

    def __init__(self, message: str, *, code: str, report_id: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.report_id = report_id


def resolve_tz(name: str | None) -> tzinfo:
    """解析时区：优先 IANA（zoneinfo，含 DST）；无 tzdata 时退化为固定偏移。"""
    name = (name or DEFAULT_TIMEZONE).strip()
    try:  # 优先标准库 zoneinfo（需系统/包 tzdata）
        from zoneinfo import ZoneInfo

        return ZoneInfo(name)
    except Exception:  # noqa: BLE001 - 缺 tzdata 或未知 key -> 固定偏移兜底
        offset = _FIXED_OFFSETS.get(name)
        if offset is None:
            for prefix, sign in (("UTC", 1.0), ("GMT", 1.0), ("UTC+", 1.0), ("UTC-", -1.0)):
                if name.upper().startswith(prefix):
                    try:
                        offset = sign * float(name[len(prefix):])
                        break
                    except ValueError:
                        offset = None
            if offset is None:
                offset = _FIXED_OFFSETS[DEFAULT_TIMEZONE]
        return timezone(timedelta(hours=offset))


def compute_period(report_type: ReportType, now_utc: datetime, tz_name: str | None) -> dict[str, Any]:
    """计算报告周期（本地日 / ISO 周），返回 UTC naive 边界 + 本地标签 + 去重 key。"""
    tz = resolve_tz(tz_name)
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    local_now = now_utc.astimezone(tz)
    if report_type == ReportType.DAILY:
        local_start = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
        local_end = local_start + timedelta(days=1)
        label = local_start.date().isoformat()
        key = f"daily:{label}"
    else:
        local_start = local_now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(
            days=local_now.weekday()
        )
        local_end = local_start + timedelta(days=7)
        iso = local_start.isocalendar()
        label = f"{iso[0]}-W{iso[1]:02d}"
        key = f"weekly:{label}"
    start_utc = local_start.astimezone(timezone.utc).replace(tzinfo=None)
    end_utc = local_end.astimezone(timezone.utc).replace(tzinfo=None)
    return {
        "start": start_utc,
        "end": end_utc,
        "label": label,
        "key": key,
        "timezone": tz_name or DEFAULT_TIMEZONE,
    }


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _parse_iso(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).replace(tzinfo=None) if value.tzinfo else value
    try:
        dt = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return dt.astimezone(timezone.utc).replace(tzinfo=None) if dt.tzinfo else dt


def _coerce(report_type: Any) -> ReportType:
    if isinstance(report_type, ReportType):
        return report_type
    return ReportType(str(report_type).lower())


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


class OperationReportsService:
    """日报 / 周报服务（只读；调度配置 + 生成 + 历史）。"""

    def __init__(
        self,
        session: Session,
        context: TenantContext,
        *,
        llm_client: Any | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.session = session
        self.context = context
        self._llm_client = llm_client
        self._clock = clock or _now_utc

    @property
    def _org(self) -> int:
        return int(self.context.organization_id)

    def _now(self) -> datetime:
        value = self._clock()
        if not isinstance(value, datetime):
            return _now_utc()
        return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)

    # ------------------------------------------------------------------
    # 调度配置
    # ------------------------------------------------------------------
    def _schedule_view(self, s: ReportSchedule) -> dict[str, Any]:
        return {
            "id": int(s.id),
            "store_id": int(s.store_id) if s.store_id is not None else None,
            "report_type": s.report_type.value if hasattr(s.report_type, "value") else str(s.report_type),
            "timezone": s.timezone,
            "enabled": bool(s.enabled),
            "schedule_hour": int(s.schedule_hour),
            "schedule_minute": int(s.schedule_minute),
            "schedule_weekday": int(s.schedule_weekday),
            "last_run_at": _iso(s.last_run_at),
            "last_period_key": s.last_period_key,
        }

    def get_schedules(self) -> list[dict[str, Any]]:
        rows = self.session.execute(
            select(ReportSchedule)
            .where(ReportSchedule.organization_id == self._org)
            .order_by(ReportSchedule.id.asc())
        ).scalars().all()
        return [self._schedule_view(r) for r in rows]

    def update_schedule(
        self,
        report_type: Any,
        *,
        enabled: bool = True,
        timezone_name: str = DEFAULT_TIMEZONE,
        schedule_hour: int = 8,
        schedule_minute: int = 0,
        schedule_weekday: int = 0,
        store_id: int | None = None,
    ) -> dict[str, Any]:
        rtype = _coerce(report_type)
        validate_store(self.session, self.context, store_id)
        if not (0 <= int(schedule_hour) <= 23):
            raise ValueError("schedule_hour 必须在 0..23")
        if not (0 <= int(schedule_minute) <= 59):
            raise ValueError("schedule_minute 必须在 0..59")
        if not (0 <= int(schedule_weekday) <= 6):
            raise ValueError("schedule_weekday 必须在 0..6（0=周一）")
        resolve_tz(timezone_name)  # 校验可解析
        scope_key = str(int(store_id)) if store_id is not None else "all"
        obj = self.session.execute(
            select(ReportSchedule).where(
                ReportSchedule.organization_id == self._org,
                ReportSchedule.scope_key == scope_key,
                ReportSchedule.report_type == rtype,
            )
        ).scalar_one_or_none()
        if obj is None:
            obj = ReportSchedule(
                organization_id=self._org, store_id=store_id, scope_key=scope_key,
                report_type=rtype, timezone=timezone_name, enabled=bool(enabled),
                schedule_hour=int(schedule_hour), schedule_minute=int(schedule_minute),
                schedule_weekday=int(schedule_weekday),
            )
            self.session.add(obj)
        else:
            obj.timezone = timezone_name
            obj.enabled = bool(enabled)
            obj.schedule_hour = int(schedule_hour)
            obj.schedule_minute = int(schedule_minute)
            obj.schedule_weekday = int(schedule_weekday)
            if store_id is not None:
                obj.store_id = int(store_id)
        self.session.commit()
        self.session.refresh(obj)
        return self._schedule_view(obj)

    # ------------------------------------------------------------------
    # 内容构建
    # ------------------------------------------------------------------
    def _build_content(self, store_id: int | None) -> dict[str, Any]:
        stats = BusinessStatsService(self.session, self.context)
        overview = stats.overview(store_id)
        cutoff = _parse_iso(overview.get("sync", {}).get("last_success_at"))
        analyses: dict[str, Any] = {}
        findings: list[dict[str, Any]] = []
        is_mock = False
        warnings: list[str] = [f"存在 {overview['sync']['failure_count']} 个失败同步任务，数据可能不完整。"] if overview["sync"]["failure_count"] else []
        limitations: list[str] = [
            "指标全部来自后端 stats API（本地镜像聚合），非实时平台直连。",
            "数据来源为本地镜像（可能来自 Mock 同步）；真实平台数据核验 = NOT VERIFIED。",
            "报告只读，不执行任何写操作，不进入 Phase 3。",
        ]
        svc = AnalysisService(self.session, self.context, llm_client=self._llm_client)
        for atype in _ANALYSIS_TYPES:
            env = svc.analyze(atype, store_id)
            analyses[atype] = env
            is_mock = is_mock or bool(env.get("is_mock"))
            for f in env.get("findings") or []:
                findings.append({"analysis_type": atype, **f})
        content = {
            "store_id": int(store_id) if store_id is not None else None,
            "overview": overview,
            "analyses": analyses,
            "findings": findings,
            "data_cutoff": _iso(cutoff),
        }
        return {
            "content": content,
            "overview": overview,
            "data_cutoff": cutoff,
            "is_mock": is_mock,
            "warnings": warnings,
            "limitations": limitations,
        }

    def _summary_text(
        self, report_type: ReportType, period: dict[str, Any], store_id: int | None,
        overview: dict[str, Any], findings: list[dict[str, Any]], cutoff: datetime | None,
        stale: bool,
    ) -> str:
        head = (
            f"{'日报' if report_type == ReportType.DAILY else '周报'} "
            f"{period['label']}（店铺：{store_id if store_id is not None else '全部'}；"
            f"时区：{period['timezone']}）"
        )
        cutoff_text = f"数据截止：{_iso(cutoff)}" if cutoff is not None else "数据截止：无成功同步（数据过期）"
        lines = [head, cutoff_text]
        if stale:
            lines.append("⚠ 无成功同步记录，报告标记为 STALE（数据过期，不提供结论性数据解读）。")
        lines.append(_sum_overview(overview))
        if findings:
            lines.append("规则结论：" + "；".join(f"[{f.get('severity')}] {f.get('title')}" for f in findings))
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # 生成 / 重新生成
    # ------------------------------------------------------------------
    def generate(
        self,
        report_type: Any,
        store_id: int | None = None,
        *,
        trigger: Any = ReportTrigger.MANUAL,
        force: bool = False,
        timezone_name: str | None = None,
        period_override: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        rtype = _coerce(report_type)
        trig = trigger if isinstance(trigger, ReportTrigger) else ReportTrigger(str(trigger).lower())
        validate_store(self.session, self.context, store_id)
        tz_name = timezone_name or DEFAULT_TIMEZONE
        now = self._now()
        period = period_override or compute_period(rtype, now, tz_name)
        scope = str(int(store_id)) if store_id is not None else "all"
        base_key = f"{rtype.value}:{scope}:{period['key']}"

        if not force:
            existing = self.session.execute(
                select(OperationReport).where(
                    OperationReport.organization_id == self._org,
                    OperationReport.idempotency_key == base_key,
                )
            ).scalar_one_or_none()
            if existing is not None and existing.status in (ReportStatus.READY, ReportStatus.STALE):
                view = self._view(existing)
                view["idempotent"] = True
                return view
            if existing is not None:
                # PENDING（上次未完成）/ FAILED（重试）复用同一行，避免幂等键唯一冲突。
                row = existing
                row.attempt = int(row.attempt or 0) + 1
                row.trigger = trig
            else:
                row = OperationReport(
                    organization_id=self._org, store_id=store_id, report_type=rtype,
                    status=ReportStatus.PENDING, trigger=trig, timezone=tz_name,
                    period_start=period["start"], period_end=period["end"],
                    period_label=period["label"], period_key=period["key"],
                    idempotency_key=base_key, version=1, attempt=1,
                )
                self.session.add(row)
        else:
            version_conds = [
                OperationReport.organization_id == self._org,
                OperationReport.report_type == rtype,
                OperationReport.period_key == period["key"],
            ]
            if store_id is not None:
                version_conds.append(OperationReport.store_id == int(store_id))
            else:
                version_conds.append(OperationReport.store_id.is_(None))
            max_version = self.session.execute(
                select(func.max(OperationReport.version)).where(*version_conds)
            ).scalar()
            version = int(max_version or 0) + 1
            row = OperationReport(
                organization_id=self._org, store_id=store_id, report_type=rtype,
                status=ReportStatus.PENDING, trigger=ReportTrigger.REGENERATE, timezone=tz_name,
                period_start=period["start"], period_end=period["end"],
                period_label=period["label"], period_key=period["key"],
                idempotency_key=f"{base_key}:v{version}", version=version, attempt=1,
            )
            self.session.add(row)
        # 先落 PENDING 行（保证幂等键占位；失败也留痕）。
        row.period_start = period["start"]
        row.period_end = period["end"]
        row.period_label = period["label"]
        row.period_key = period["key"]
        row.timezone = tz_name
        self.session.commit()
        self.session.refresh(row)

        try:
            built = self._build_content(store_id)
        except Exception as exc:  # noqa: BLE001 - 失败留痕，交给上层重试
            row.status = ReportStatus.FAILED
            row.error_code = getattr(exc, "code", "generation_failed")
            self.session.commit()
            raise OperationReportError(
                f"报告生成失败：{row.error_code}", code=row.error_code, report_id=int(row.id)
            ) from exc

        cutoff: datetime | None = built["data_cutoff"]
        stale = cutoff is None
        row.data_cutoff = cutoff
        row.data_source = "stats_api"
        row.is_mock = bool(built["is_mock"])
        row.warnings = built["warnings"]
        row.limitations = built["limitations"] + ([] if not stale else ["无成功同步记录，报告标记 STALE（数据过期），不伪造数据。"])
        row.content = built["content"]
        row.summary = self._summary_text(
            rtype, period, store_id, built["overview"], built["content"]["findings"], cutoff, stale
        )
        row.status = ReportStatus.STALE if stale else ReportStatus.READY
        row.generated_at = self._now().astimezone(timezone.utc).replace(tzinfo=None)
        self.session.commit()
        self.session.refresh(row)
        view = self._view(row)
        view["idempotent"] = False
        return view

    def regenerate(self, report_id: int) -> dict[str, Any]:
        row = self._get_row(report_id)
        period = {
            "start": row.period_start, "end": row.period_end,
            "label": row.period_label, "key": row.period_key, "timezone": row.timezone,
        }
        rtype = row.report_type if isinstance(row.report_type, ReportType) else ReportType(str(row.report_type))
        return self.generate(
            rtype, int(row.store_id) if row.store_id is not None else None,
            trigger=ReportTrigger.REGENERATE, force=True,
            timezone_name=row.timezone, period_override=period,
        )

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def _get_row(self, report_id: int) -> OperationReport:
        row = self.session.execute(
            select(OperationReport).where(
                OperationReport.organization_id == self._org,
                OperationReport.id == int(report_id),
            )
        ).scalar_one_or_none()
        if row is None:
            raise LookupError(f"报告不存在：{report_id}")
        return row

    def get_report(self, report_id: int) -> dict[str, Any]:
        return self._view(self._get_row(report_id))

    def list_reports(
        self,
        *,
        report_type: Any | None = None,
        store_id: int | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        stmt = select(OperationReport).where(OperationReport.organization_id == self._org)
        if report_type is not None:
            stmt = stmt.where(OperationReport.report_type == _coerce(report_type))
        if store_id is not None:
            stmt = stmt.where(OperationReport.store_id == int(store_id))
        stmt = stmt.order_by(OperationReport.id.desc()).limit(max(1, min(int(limit), 200)))
        rows = self.session.execute(stmt).scalars().all()
        return [self._view(r) for r in rows]

    # ------------------------------------------------------------------
    # 调度扫描（Celery 定时调用）
    # ------------------------------------------------------------------
    def run_due(self, now: datetime | None = None) -> list[dict[str, Any]]:
        now = now or self._now()
        schedules = self.session.execute(
            select(ReportSchedule).where(
                ReportSchedule.organization_id == self._org,
                ReportSchedule.enabled.is_(True),
            )
        ).scalars().all()
        generated: list[dict[str, Any]] = []
        for sched in schedules:
            rtype = sched.report_type if isinstance(sched.report_type, ReportType) else ReportType(str(sched.report_type))
            tz = resolve_tz(sched.timezone)
            local_now = now.astimezone(tz)
            period = compute_period(rtype, now, sched.timezone)
            if sched.last_period_key == period["key"]:
                continue  # 本周期已生成
            due = (local_now.hour, local_now.minute) >= (int(sched.schedule_hour), int(sched.schedule_minute))
            if rtype == ReportType.WEEKLY and local_now.weekday() != int(sched.schedule_weekday):
                due = False
            if not due:
                continue
            try:
                report = self.generate(
                    rtype, int(sched.store_id) if sched.store_id is not None else None,
                    trigger=ReportTrigger.SCHEDULED, timezone_name=sched.timezone,
                    period_override=period,
                )
            except OperationReportError as exc:
                generated.append({"schedule_id": int(sched.id), "error_code": exc.code, "report_id": exc.report_id})
                continue
            sched.last_run_at = now.astimezone(timezone.utc).replace(tzinfo=None)
            sched.last_period_key = period["key"]
            self.session.commit()
            generated.append(report)
        return generated

    # ------------------------------------------------------------------
    # 视图
    # ------------------------------------------------------------------
    def _view(self, r: OperationReport) -> dict[str, Any]:
        def _val(v: Any) -> Any:
            return v.value if hasattr(v, "value") else v

        return {
            "id": int(r.id),
            "store_id": int(r.store_id) if r.store_id is not None else None,
            "report_type": _val(r.report_type),
            "status": _val(r.status),
            "trigger": _val(r.trigger),
            "timezone": r.timezone,
            "period_start": _iso(r.period_start),
            "period_end": _iso(r.period_end),
            "period_label": r.period_label,
            "period_key": r.period_key,
            "data_cutoff": _iso(r.data_cutoff),
            "data_source": r.data_source,
            "is_mock": bool(r.is_mock),
            "version": int(r.version or 1),
            "attempt": int(r.attempt or 0),
            "idempotency_key": r.idempotency_key,
            "summary": r.summary,
            "content": r.content,
            "warnings": r.warnings,
            "limitations": r.limitations,
            "error_code": r.error_code,
            "generated_at": _iso(r.generated_at),
            "created_at": _iso(r.created_at),
        }


__all__ = [
    "OperationReportsService",
    "OperationReportError",
    "compute_period",
    "resolve_tz",
    "DEFAULT_TIMEZONE",
]
