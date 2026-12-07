"""CapabilitySet：能力门控（fail-closed，契约 §2.3 / §4）。

- ``supports(cap)``：是否在已授权且已启用的能力集内。
- ``require(cap)``：入口门控；不支持/未授权 -> ``CapabilityNotSupportedError``。
- ``require_pii(cap)``：访问未脱敏敏感数据门控；未获批 -> ``CapabilityRequiresApprovalError``。
  **禁止静默降级**。
"""
from __future__ import annotations

from .exceptions import CapabilityNotSupportedError, CapabilityRequiresApprovalError
from .models import Capability


class CapabilitySet:
    """已授权能力集 + 敏感数据（PII）审批状态。

    ``granted`` 为最终可执行能力（已扣除 UNVERIFIED/DISABLED/未授权）。
    ``approvals`` 为「需要额外审批且**已获批**」的能力集合（如订单 PII）。

    语义区分：
    - ``require(cap)``：基础能力门控（不支持/未授权 -> fail-closed）。
    - ``require_pii(cap)``：访问**未脱敏敏感数据**的门控；未获批 ->
      ``CapabilityRequiresApprovalError``。**默认脱敏读不受此限**。
    """

    def __init__(
        self,
        granted: frozenset[Capability],
        approvals: frozenset[Capability] = frozenset(),
        unsupported_reasons: dict[Capability, str] | None = None,
    ) -> None:
        self._granted = frozenset(granted)
        self._approvals = frozenset(approvals)
        self._unsupported_reasons = dict(unsupported_reasons or {})

    @property
    def granted(self) -> frozenset[Capability]:
        return self._granted

    @property
    def approvals(self) -> frozenset[Capability]:
        """已获批访问未脱敏敏感数据的能力集合（只读）。"""
        return self._approvals

    @property
    def unsupported_reasons(self) -> dict[Capability, str]:
        """能力被拒原因快照（只读拷贝）。"""
        return dict(self._unsupported_reasons)

    def supports(self, cap: Capability) -> bool:
        return cap in self._granted

    def pii_approved(self, cap: Capability) -> bool:
        """是否已获批访问该能力下的未脱敏敏感数据。"""
        return cap in self._approvals

    def require(self, cap: Capability) -> None:
        if cap in self._granted:
            return
        reason = self._unsupported_reasons.get(cap, "capability_not_supported")
        raise CapabilityNotSupportedError(
            f"能力 {cap.value} 不受支持或被禁用（{reason}）",
            api_name=cap.value,
        )

    def require_pii(self, cap: Capability) -> None:
        """访问未脱敏敏感数据前的门控（fail-closed）。"""
        self.require(cap)  # 基础能力需先受支持
        if cap not in self._approvals:
            raise CapabilityRequiresApprovalError(
                f"能力 {cap.value} 的未脱敏敏感数据需额外审批且尚未获批",
                api_name=cap.value,
            )

    def __contains__(self, cap: object) -> bool:  # 支持 `cap in capability_set`
        return isinstance(cap, Capability) and cap in self._granted

    def __repr__(self) -> str:
        return f"CapabilitySet(granted={sorted(c.value for c in self._granted)})"
