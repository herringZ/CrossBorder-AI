"""P2.9-05 同步任务**合法状态机**（显式转移表 + 强弱校验）。

状态集合（见 ``app.models.enums.SyncJobStatus``）：

    PENDING ──► RUNNING ──► SUCCESS
       │           │    └──► PARTIAL_SUCCESS ──► RUNNING (断点续传/续跑)
       │           │    └──► FAILED ──► RUNNING (重试)
       │           └───────► CANCELLED
       ├─────────► FAILED   （超时回收：卡死 PENDING）
       └─────────► CANCELLED

- **终态**（SUCCESS / CANCELLED）不可再转移（不可变）。
- **可恢复态**：FAILED（修复后重试）/ PARTIAL_SUCCESS（断点续跑）允许回到 RUNNING ——
  满足「同步失败能恢复」；这不会掩盖失败（状态如实记录），仅允许受控重试/续传。
- 一切状态写入均经本模块校验；非法转移抛 ``SyncJobStateError``（API 层映射 409）。
- 幂等设置（目标 == 当前）视为合法且 no-op，便于重放/重试。

本模块纯函数、无 DB 依赖，便于单测与复用（调度器 / Worker / API 共用同一张转移表）。
"""
from __future__ import annotations

from app.models.enums import SyncJobStatus

S = SyncJobStatus

#: 显式合法转移表（白名单；未列出即非法）。
ALLOWED_TRANSITIONS: dict[SyncJobStatus, frozenset[SyncJobStatus]] = {
    S.PENDING: frozenset({S.RUNNING, S.CANCELLED, S.FAILED}),
    S.RUNNING: frozenset({S.SUCCESS, S.PARTIAL_SUCCESS, S.FAILED, S.CANCELLED}),
    # 可恢复：部分成功/失败可续跑或重试（不掩盖失败，仅允许受控恢复）。
    S.PARTIAL_SUCCESS: frozenset({S.RUNNING, S.FAILED, S.CANCELLED}),
    S.FAILED: frozenset({S.RUNNING, S.CANCELLED}),
    S.SUCCESS: frozenset(),
    S.CANCELLED: frozenset(),
}

#: 终态集合（不可再转移）：仅成功/取消。失败与部分成功属「可恢复」。
TERMINAL_STATUSES: frozenset[SyncJobStatus] = frozenset({S.SUCCESS, S.CANCELLED})

#: 可重试/可续跑状态：PENDING 首次、FAILED 重试、PARTIAL_SUCCESS 断点续跑。
RETRYABLE_STATUSES: frozenset[SyncJobStatus] = frozenset(
    {S.PENDING, S.FAILED, S.PARTIAL_SUCCESS}
)


class SyncJobStateError(Exception):
    """非法状态转移（API 层映射 HTTP 409 `invalid_state_transition`）。"""


def _to_status(value) -> SyncJobStatus:
    if isinstance(value, SyncJobStatus):
        return value
    if hasattr(value, "value"):
        return SyncJobStatus(value.value)
    return SyncJobStatus(str(value))


def is_terminal(status) -> bool:
    """是否终态（不可再变更）。"""
    return _to_status(status) in TERMINAL_STATUSES


def can_transition(source, target) -> bool:
    """当前状态能否合法转移到目标状态（目标==当前视为合法 no-op）。"""
    src = _to_status(source)
    dst = _to_status(target)
    if src == dst:
        return True
    return dst in ALLOWED_TRANSITIONS.get(src, frozenset())


def can_retry(status) -> bool:
    """当前状态是否允许「重新执行/续跑」（PENDING 首次 / FAILED 重试 / PARTIAL 续跑）。

    RUNNING（他 worker 执行中）、SUCCESS（已完成）、CANCELLED（已取消）不可直接重跑。
    """
    return _to_status(status) in RETRYABLE_STATUSES


def assert_transition(source, target) -> None:
    """校验状态转移合法，非法抛 ``SyncJobStateError``（含可读原因）。"""
    if not can_transition(source, target):
        raise SyncJobStateError(
            f"非法状态转移: {_to_status(source).value} -> {_to_status(target).value}"
        )


def apply_transition(job, target) -> bool:
    """对 ORM ``SyncJob`` 应用一次合法转移；非法抛错；返回是否发生变更（no-op 返回 False）。"""
    src = _to_status(job.status)
    dst = _to_status(target)
    assert_transition(src, dst)
    if src == dst:
        return False
    job.status = dst
    return True


__all__ = [
    "ALLOWED_TRANSITIONS",
    "TERMINAL_STATUSES",
    "RETRYABLE_STATUSES",
    "SyncJobStateError",
    "is_terminal",
    "can_transition",
    "can_retry",
    "assert_transition",
    "apply_transition",
]
