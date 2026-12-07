# P2.6-005 · OBS-1 删除流程事务一致性安全整改 · 验收报告

> 任务：P2.6-005 OBS-1 安全整改（`pii_dsr_service.py` 删除流程通用异常分支的事务一致性）。
> 执行：Security Agent（team `p26-005-biz-006`）。
> 基线：HEAD `477d59a`（工作树 clean）。**未进入 Phase 3**，未实现任何写能力（商品发布/调价/库存写入）。
> 范围：仅 `backend/app/services/pii_dsr_service.py` + 对应测试 + 本文档 + `docs/SECURITY.md`。
> 环境：本机仅 Python 3.13.16（`backend/.venv`），无 Python 3.12 → **Python 3.12 / 真实 MySQL8 / Redis / Celery = NOT VERIFIED**。

---

## 一、背景与问题（OBS-1）

观察来源：`docs/P2_6_003_004_CLOSURE.md` §七 OBS-1（low，非阻断，非当时改动引入）：

> `pii_dsr_service.py` `confirm` 通用 `except Exception` 分支在 `delete_subject_pii` 已 flush 部分变更后先 `commit()` 再抛错，极端边界可能留下「部分删除 + FAILED」。

### 1.1 缺陷机理（修复前）

`PiiService.delete_subject_pii` 的执行序列为：

1. 将 `buyer_name / buyer_phone / buyer_address` 置空、`status = PURGED`；
2. `self.session.flush()` —— **把「部分删除」写入当前事务（未提交）**；
3. `self.audit.record("pii.delete", ...)` —— 若此步（或其后任何步骤）抛异常……

而 `PiiDsrService.confirm` 的**通用** `except Exception` 分支当时为：

```python
req.status = DsrStatus.FAILED
req.result = {...}
try: self.audit.record("..._failed", ...)
except: pass
self.session.commit()          # ← OBS-1：把 delete_subject_pii 已 flush 的「部分删除」一并提交
raise DsrError("执行失败，请联系管理员")
```

后果：**部分 PII 已删除（PURGED / 字段置空）却与 `DSR=FAILED` 一起提交**，产生「事实上删了一部分，但单据记录为失败」的状态不一致；且若异常发生在 flush 期间，会话可能进入需回滚的失败态，在其上继续写可能抛 `PendingRollbackError`。

### 1.2 安全/合规影响

- **数据一致性**：DSR 终态 `FAILED` 与真实 PII 状态不符，掩盖了一次部分删除，影响 PDPA 删除请求的可审计性与可重试性。
- **可恢复性**：部分删除不可逆（字段已清空），错误地把「未完成」标为「失败」会误导运营/合规判断。

---

## 二、整改方案（显式事务策略）

只在 `backend/app/services/pii_dsr_service.py` 内整改，**不新造事务框架、不改 `PiiService`**（保持加密与保留策略、N1 语义）。

### 2.1 新增两个事务辅助方法

- `_safe_rollback()`：回滚当前会话；连接异常时也不抛出（失败兜底不掩盖原始错误）。
- `_record_execution_failure(req_id, *, is_export, exc)`——**OBS-1 显式事务策略**：
  1. **先 `rollback()`**：丢弃失败事务中的一切未提交变更，尤其是 `delete_subject_pii` 在 flush 后残留的**部分 PII 删除**；**绝不在同一失败事务里继续写、绝不 `commit()` 部分删除**。
  2. 回滚后**在干净的新（独立）事务**中：按主键重新取回权威 DSR 行 → 置 `status=FAILED`、写脱敏 `result`（仅错误类型/时间，无 PII 明文）→ 记 `<action>_failed` 审计 → `commit`。
  3. 若失败状态/失败审计自身写入失败：再次回滚并抛 `AuditFailedError`（→ 503 `audit_failed`，**fail-closed**），绝不伪造成功、不静默吞掉审计失败。

### 2.2 `_execute_delete` 拆分事务边界（区分原事务 vs 独立事务）

1. **`pii.delete_started`**（fail-closed）：审计后**在独立事务中 `commit()`**。这样即使后续删除事务回滚，删除「开始」事件仍持久保留 → **N1 顺序不受回滚影响**。提交失败 → `AuditFailedError`（503），不执行删除。
2. 进入 `EXECUTING`，调用 `PiiService.delete_subject_pii`（内部会 flush 部分变更）。
3. 删除成功后才记 **`pii.delete_executed`**（fail-closed）；此审计失败 → `AuditFailedError` → confirm 回滚（撤销删除）并 503。
4. 删除执行/后端异常：回到 `confirm` 通用 `except` → `_record_execution_failure(...)`：**先 rollback（丢弃部分删除），再在独立事务置 FAILED + 记 `pii.delete_failed`**。

### 2.3 `confirm` 失败分支（修复要点）

- **移除**「先 `commit()` 再抛错」的历史写法。
- `except AuditFailedError`：清临时文件（导出）+ `_safe_rollback()` + 原样抛出（503 fail-closed）。
- `except Exception`：清临时文件（导出）+ `_record_execution_failure(...)`（**先回滚再独立事务置 FAILED/记失败审计**）+ 抛 `DsrError`（400）。
- 导出路径不受副作用影响（`pii.export_failed` 同步走同一显式策略）。

### 2.4 不变量保持

- **N1 顺序**：`delete_started` →（实际删除）→ `delete_executed`；失败时 `delete_started` → `delete_failed`，**绝不**在删除成功前写 `delete_executed`。
- **不得伪造成功审计**：`delete_executed` 仅在 `delete_subject_pii` 返回成功之后记录。
- **审计失败 fail-closed**：`delete_started` / `delete_executed` / 失败审计任一写入失败 → 拒绝执行 / 503，不返回成功。
- **无部分删除提交**：失败路径先回滚，PII 完整恢复；`DSR=FAILED` 与真实 PII 状态一致。
- **无 PII 明文外泄**：失败 `result` / 审计 detail 仅含错误类型名，无 PII 明文。

---

## 三、新增测试（8 类，backend 与 qa 各 9 个用例）

`backend/tests/test_pii_dsr_api.py` 与 `qa/test_sec_p2_pii_api.py` 各新增一组 `OBS-1` 用例（N1 回归拆成功/失败两条，共 9 个函数覆盖 8 类）：

| # | 类别 | backend 用例 | qa 用例 | 关键断言 |
|---|---|---|---|---|
| ① | 删除前异常 | `test_obs1_delete_pre_delete_exception_no_partial` | `test_obs1_delete_pre_delete_exception_no_partial` | 后端在改动 PII 前抛错 → PII 完整、DSR=failed、started+failed 有、executed 无 |
| ② | flush 后异常（**OBS-1 核心**） | `test_obs1_delete_flush_then_exception_rolls_back_partial` | `test_obs1_delete_flush_then_exception_rolls_back_partial` | 部分删除已 flush 后抛错 → **回滚**，`row.status != PURGED`、buyer 三字段恢复；DSR=failed；started+failed 有、executed 无 |
| ③ | 删除后审计失败 | `test_obs1_delete_executed_audit_failure_failclosed_rolls_back` | `test_obs1_delete_executed_audit_failure_failclosed` | `delete_executed` 审计失败 → 503 `audit_failed`、回滚删除、不 completed、无 executed |
| ④ | 删除失败状态一致性 | `test_obs1_delete_failure_state_consistency` | `test_obs1_delete_failure_state_consistency` | DSR=failed、`completed_at` 空、`result.error=RuntimeError`、无 PII 明文 |
| ⑤ | 重复幂等 | `test_obs1_delete_repeat_confirm_idempotent` | `test_obs1_delete_repeat_confirm_idempotent` | completed 后重复 confirm → 200 completed；仅一次 `delete_executed` |
| ⑥ | 跨租户拒绝 | `test_obs1_delete_cross_tenant_rejected` | `test_obs1_delete_cross_tenant_rejected` | org B 读 org A DSR / 对 org A store 发起删除 → 403 |
| ⑦ | 未审批拒绝 | `test_obs1_delete_without_approval_rejected` | `test_obs1_delete_without_approval_rejected` | 未审批 confirm → 403 `approval_required`；PII 不删除、DSR 不 completed |
| ⑧ | N1 回归 | `test_obs1_n1_success_order` + `test_obs1_n1_failure_order` | `test_obs1_n1_success_order` + `test_obs1_n1_failure_order` | 成功：started 在 executed 之前且 PII=PURGED；失败：started→failed，绝无 executed |

> ②是「修复前必失败、修复后必通过」的回归锁：临时移除失败分支的 `rollback()`（复现旧「先 commit 再抛错」）时，该用例在 `assert row.status != PIIStatus.PURGED` 处失败（`PIIStatus.PURGED`），证明其真实覆盖 OBS-1；恢复 `rollback()` 后通过。此对照已在本地实测（见 §五）。

---

## 四、代码变更

| 文件 | 变更内容 |
|---|---|
| `backend/app/services/pii_dsr_service.py` | 新增 `_safe_rollback` / `_record_execution_failure`（OBS-1 显式事务策略）；重写 `confirm` 失败分支（先回滚再独立事务置 FAILED/记失败审计，移除先 commit 再抛错）；`_execute_delete` 拆分「开始审计独立提交」与「实际删除事务」，N1 顺序保持；`_audit_or_fail` 复用 `_safe_rollback` |
| `backend/tests/test_pii_dsr_api.py` | 新增 9 个 OBS-1 用例（8 类） |
| `qa/test_sec_p2_pii_api.py` | 新增 9 个 OBS-1 用例（8 类，独立复核矩阵） |
| `docs/P2_6_005_ACCEPTANCE.md` | 本验收报告 |
| `docs/SECURITY.md` | 追加 §6.5.1「P2.6-005 OBS-1 删除事务一致性整改」 |

---

## 五、真实测试结果（本机可执行范围内如实记录）

执行环境：`backend/.venv`（Python **3.13.16**），内存 SQLite + FastAPI TestClient（无 Docker/MySQL/Redis）。

| 命令 | 结果 |
|---|---|
| `backend\.venv\Scripts\python.exe -m pytest tests/test_pii_dsr_api.py -q` | **39 passed**（原 30 + 新增 9） |
| `backend\.venv\Scripts\python.exe -m pytest ..\qa\test_sec_p2_pii_api.py -q` | **59 passed, 1 skipped**（1 skip = 0600 POSIX-only；原 50+1 + 新增 9） |
| `backend\.venv\Scripts\python.exe -m pytest`（全量 backend） | **189 passed, 3 skipped**（3 skip = 真实中间件集成），exit 0 |
| `backend\.venv\Scripts\python.exe -m pytest ..\qa`（全量 qa） | **235 passed, 2 skipped**（2 skip = docker CLI + 0600 POSIX-only），exit 0 |

**OBS-1 回归锁对照（本地实测）**：临时移除 `_record_execution_failure` 的首个 `self._safe_rollback()`（复现旧「先 commit 再抛错」行为）后，`test_obs1_delete_flush_then_exception_rolls_back_partial` **失败**（`AssertionError: row.status == PIIStatus.PURGED`）；恢复后 **通过**。证明该用例真实捕获原始缺陷。

---

## 六、未解决 / NOT VERIFIED（如实标注，未伪造）

- **Python 3.12 = NOT VERIFIED**：本机仅 Python 3.13.16，3.13 结果不替代 3.12。
- **真实 MySQL8 / Redis / Celery / Beat = NOT VERIFIED**：本机无 Docker/MySQL/Redis；全部测试为内存 SQLite + 合成数据。
- **真实 DB 事务/隔离级别下的回滚语义 = NOT VERIFIED**：SQLite 内存事务回滚已测；MySQL InnoDB 真实事务回滚、并发锁行为未在真实库验证。
- **AUD-1 真实 DB GRANT 执行/篡改被拒 = NOT VERIFIED**（沿用既有结论）。
- 本次**未进入 Phase 3**、未新增任何写能力。

---

## 七、风险与后续建议

- 残留风险：`_execute_delete` 在删除前独立提交 `delete_started`（+ `delete_confirmed`）。若进程在「开始审计已提交、完成/失败未提交」之间崩溃，DSR 保持 `approved`（可重试），审计留 `delete_started` 无终态事件——属可接受的不完整尝试（可重试且未发生部分删除）。真实库崩溃恢复行为 **NOT VERIFIED**。
- 建议：后续在真实 MySQL8 环境复跑本用例集与并发/崩溃恢复场景；如需更强隔离，可评估在 `PiiService.delete_subject_pii` 内部使用 SAVEPOINT（本次受 inScope 限制未改 `pii_service.py`）。

---

## 八、结论

- OBS-1 已整改：删除失败**先回滚**（丢弃部分 PII 删除），再在**独立事务**置 `FAILED` + 记 `delete_failed`（fail-closed）；**不存在**「部分删除 + DSR=FAILED」提交路径。
- N1（`delete_started` → `delete_executed` / `delete_failed`）顺序保持、不伪造成功审计、审计失败 fail-closed、无 PII 明文外泄，均以新增 8 类用例（含修复前必失败的核心回归锁）验证。
- 全量 backend 189 passed / qa 235 passed，0 失败 0 错误；未进入 Phase 3。
