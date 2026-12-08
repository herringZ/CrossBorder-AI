# Alembic 迁移发布规范（P2.11 TASK-09）

> 迁移不是「跑一下 alembic」那么简单：必须**可追踪、可前滚、可回滚、不并发、先备份、跑后校验**。
> 工具：`scripts/db/migration_guard.py`、`scripts/db/deploy_migrate.py`（见 `scripts/db/README.md`）。

## 1. 可追踪（Traceable）

- 每个 `versions/*.py` **必须**显式声明 `revision` 与 `down_revision`；版本链必须**单头、线性、无悬空**。
- 断言命令（静态、无需 DB）：
  ```bash
  python scripts/db/migration_guard.py check-tree --json
  ```
  返回 `head` / `heads` / `bases` / `chain_ok`；多头（branching）或悬空引用直接 FAIL。

## 2. 启动前检查 + 失败停止（Fail-stop）

- 应用/迁移启动前比对「DB 当前 alembic 版本」与「代码 head」：
  ```bash
  DATABASE_URL=... python scripts/db/migration_guard.py check-db --lock-timeout 30 --json
  ```
  - 存在 **pending**（db != head）→ **非零退出，拒绝启动**（禁止未迁移到位就服务流量）；
  - DB 版本不在迁移树中（漂移/未知）→ 失败；
  - 任一静态检查失败 → 失败。
- `deploy_migrate.py` 任一步失败即非零退出，**绝不带病继续**。

## 3. 不并发、无协调的迁移（Serialize with advisory lock）

- 迁移**只能**由单一协调进程执行（Compose 中为一次性 `migrate` 服务）。
- `deploy_migrate.py` 在整个 `alembic upgrade` 期间持有 MySQL advisory lock
  `GET_LOCK('crossborder:alembic', N)`；拿不到锁说明另一迁移在跑 → **立即失败**，绝不并发 DDL。
- `migration_guard.py check-db --lock-timeout` 可用于外部探针同样验证锁被占用。

## 4. 生产前备份（Backup before migrate）

- 生产迁移前**必须**先有一份通过 sha256/gzip/binlog 校验的备份：
  ```bash
  python scripts/db/deploy_migrate.py --require-backup \
      --backup-manifest /var/backups/mysql/<id>.manifest.json --json
  ```
  未提供或校验失败 → 拒绝迁移（`step=prebackup` 失败）。

## 5. 不可逆标注（Irreversible annotation）

- 约定：凡 `downgrade()` 会**丢数据**（`op.drop_table` / `op.drop_column` / `op.execute` 的
  `DROP|TRUNCATE|DELETE`）的迁移，须在其文档字符串注释 `IRREVERSIBLE: <原因>`。
- `migration_guard.py check-tree` 自动识别并以 `irreversible` 列出；未标注者给 WARN
  （`--strict-irreversible` 升级为 FAIL）。
- **现状**：`0001..0015` 中 `0002/0004/0005/0006/0007/0008/0009/0010/0011/0012/0014/0015`
  的 downgrade 为删表/删列（数据有损）→ 均属**不可逆**。这意味着——
  **`downgrade` 不是默认回滚手段**（见下）。

## 6. 回滚策略（禁止把 downgrade 当默认回滚）

按优先级：

1. **应用层回滚（首选）**：新代码对旧 schema **向后兼容**（expand-contract），回滚应用无需回滚 schema。
2. **Expand-Contract 分阶段**（schema 变更默认姿势）：
   - Expand：新增列/表（可空/有默认），旧代码继续工作；
   - Migrate：双写/回填数据；
   - Contract：确认无旧代码依赖后，再在**后续版本**删除旧列/旧表。
   - 一次发布**只做 Expand 或 Contract 之一**，绝不「同版本既加又删」。
3. **备份 + PITR 恢复**：数据被误改/需回到历史点时，用全量备份 + binlog 前滚/定点恢复
   （见 `docs/P2.11_BACKUP_RESTORE.md`）。
4. **`alembic downgrade` 仅限非生产、且迁移被标注可逆**的应急手段；**生产默认禁用**，
   因为它通常 `drop_table`、`drop_column` → **丢数据**。

> 结论：**不要把 `downgrade` 当作默认回滚方案**。生产回滚 = 应用回滚 + expand-contract + 备份/PITR。

## 7. 迁移后校验（Post-verify）

- `deploy_migrate.py` 迁移后再次读取 `alembic_version`，必须 `== head`；并校验关键表齐全
  （`users/organizations/stores/platform_credentials/shopee_products/shopee_orders/
  shopee_inventory/operation_reports/operation_suggestions/audit_logs/alembic_version`）。
- 任一不满足 → 失败（不回滚 schema，按「应用回滚 / 备份恢复」处置）。

## 8. 命令速查

```bash
python scripts/db/migration_guard.py check-tree            # 静态：单头/线性/不可逆/破坏性
python scripts/db/migration_guard.py check-db --lock-timeout 30   # 动态：pending 即 fail-stop
python scripts/db/deploy_migrate.py --dry-run              # 只做静态检查
python scripts/db/deploy_migrate.py --require-backup --backup-manifest <m.json>
```

> 真实执行证据（本机 MySQL 8.0.37）：`deploy_migrate.py` 将空库迁移至
> `0015_llm_cost_ledger`，单头线性，耗时 6.41 s，迁移后版本/关键表校验 PASS
> （见 `scripts/db/evidence/restore_drill_report.json`）。
