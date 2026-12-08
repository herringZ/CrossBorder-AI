# scripts/db — MySQL 备份/恢复 + 迁移发布安全工具（P2.11 TASK-08/09）

本目录提供生产可用的 MySQL 备份 / 恢复 / 迁移发布安全工具，以及一个**真实**的
备份→恢复演练编排。所有脚本遵循「**真实证据、不伪造**」：无法连库/无 Docker 的步骤
显式标注 NOT VERIFIED，可在纯本地跑的静态校验与文件级校验则完整可测。

## 文件清单

| 文件 | 作用 | 依赖 |
|---|---|---|
| `verify_backup.py` | 备份清单构建/校验（sha256、gzip 完整性、加密声明、binlog 坐标、GFS 保留计划）。**纯本地，无 DB**。 | Python |
| `migration_guard.py` | 迁移发布安全检查：`check-tree`（单头/线性/无悬空/不可逆/破坏性扫描）、`check-db`（DB 当前版本 vs head，pending 即 fail-stop，可选 MySQL advisory lock）。 | Python（`check-db` 需 DB 驱动） |
| `deploy_migrate.py` | 发布迁移编排：静态检查 → （可选）生产前备份校验 → **advisory lock** → `alembic upgrade head` → 迁移后校验。只前滚，不默认 downgrade。 | Python + Alembic + DB |
| `backup_mysql.ps1` / `backup_mysql.sh` | 全量 + binlog 逻辑备份：一致快照、gzip、可选加密（gpg/openssl）、sha256 清单、GFS 保留、异地拷贝、失败告警。 | mysqldump/mysql |
| `restore_mysql.ps1` / `restore_mysql.sh` | 受保护的非生产恢复（`-ConfirmNonProd`、拒 production、拒同名/含 prod 目标，先校验清单再恢复）。 | mysql |
| `deploy_migrate.ps1` / `deploy_migrate.sh` | `deploy_migrate.py` 的薄封装。 | Python |
| `seed_drill_data.py` | 演练用跨租户代表数据播种（org/store/product/order/inventory/report/suggestion），ORM 写入。 | Python + 后端模型 |
| `table_counts.py` | 逐表行数探针，用于恢复前后数量核对。 | Python + DB |
| `restore_drill.ps1` | **真实端到端演练**：两套独立 MySQL 实例（源含 binlog / 干净目标），迁移→播种→备份→校验→恢复到干净实例→行数核对→binlog PITR→应用连接→RPO/RTO 实测，产出 JSON 证据。 | 本机 MySQL 发行版 |
| `evidence/restore_drill_report.json` | 上述演练产出的真实证据（RPO/RTO/逐表行数）。 | — |

## 快速上手

```bash
# 备份（Linux）
MYSQL_PWD=*** ./backup_mysql.sh --user backup --database crossborder --backup-dir /var/backups/mysql \
    --encryption gpg --gpg-recipient ops@example.com --offsite /mnt/offsite/mysql

# 校验一枚备份（纯本地）
python verify_backup.py verify --manifest /var/backups/mysql/x.manifest.json --require-encryption

# 保留策略（GFS，dry-run）
python verify_backup.py plan-retention --backup-dir /var/backups/mysql --daily 7 --weekly 4 --monthly 6

# 迁移前静态检查 / 迁移前版本比对（pending 即失败）
python migration_guard.py check-tree --json
DATABASE_URL=... python migration_guard.py check-db --lock-timeout 30 --json

# 发布迁移（要求先有通过校验的备份；advisory lock 串行化；迁移后校验）
python deploy_migrate.py --require-backup --backup-manifest /var/backups/mysql/x.manifest.json --json

# 恢复到独立非生产实例
./restore_mysql.sh --manifest /var/backups/mysql/x.manifest.json --target-host 127.0.0.1 \
    --target-port 3312 --target-user restorer --confirm-non-prod
```

```powershell
# Windows
pwsh scripts/db/backup_mysql.ps1 -User backup -Database crossborder -BackupDir D:\backups -Encryption gpg -GpgRecipient ops@example.com
pwsh scripts/db/restore_drill.ps1            # 真实演练（需本机 MySQL 发行版）
```

## 真实演练结果（本机 MySQL 8.0.37，见 evidence/restore_drill_report.json）

| 指标 | 实测 |
|---|---|
| 迁移 0001→0015（deploy_migrate.py，单头线性） | 6.41 s |
| 全量备份（含 binlog 坐标 bootstrap） | 2.12 s / 7,914 B（gzip）/ sha256 校验 PASS |
| 恢复到干净独立实例（RTO 组成） | 4.56 s |
| binlog PITR 重放（RPO→0 组成） | 1.09 s |
| **RTO（恢复+重放+核对）** | **5.65 s** |
| **RPO（行丢失）** | 全量备份单独恢复丢 2 行；重放 binlog 后 **0 行丢失** |
| 逐表行数核对 | 除备份后写入的 2 行外全部一致；PITR 后全部一致 |
| 应用连接（ORM 读） | OK（organizations=2, alembic_version=0015_llm_cost_ledger） |

> 演练双实例均为 127.0.0.1 临时端口 + 全新 datadir 的一次性实例，**绝不触碰生产**。

详细方案见 `docs/P2.11_BACKUP_RESTORE.md` 与 `docs/P2.11_RELEASE_ROLLBACK.md`。
