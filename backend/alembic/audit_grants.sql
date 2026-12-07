-- =============================================================================
-- AUD-1 审计防篡改 DB 权限（P2.6-003 / T4）—— MySQL 8 参考脚本
-- =============================================================================
-- 目标：应用「运行账号」对 audit_logs 仅 SELECT/INSERT，禁止 UPDATE/DELETE。
--       迁移/DDL 由独立的「迁移账号」执行；两者分离，运行账号无 DDL 权限。
--
-- 关键语义（MySQL 权限模型）：
--   库级（db.*）授权会「叠加」到表上，且**表级 REVOKE 无法撤销库级授予的权限**。
--   因此**绝不能**先 `GRANT ... UPDATE, DELETE ON `crossborder`.*` 再对 audit_logs
--   `REVOKE UPDATE, DELETE`（既无效、且 REVOKE 不存在的表级权限会报错中止）。
--   正确做法：**逐表按需授予最小 DML**；audit_logs 仅 `GRANT SELECT, INSERT`；
--   全程不对 `crossborder`.* 授予 UPDATE/DELETE。
--
-- 重要（准确表述，契约 §1.8）：
--   本 DB 权限边界只约束「应用运行账号」。数据库管理员/DBA 拥有更高权限，
--   **不得宣称管理员/DBA 也无法篡改审计**。本脚本防止应用进程（或凭该账号
--   执行的应用代码/被攻陷进程）篡改或删除审计记录，不防止 DBA。
--
-- 真实 MySQL 8 执行 = NOT VERIFIED：本机无 Docker/MySQL，脚本未在真实实例验证。
-- 部署时由 DBA/迁移流程执行，并把结果回填验收报告。
-- =============================================================================

-- ---------------------------------------------------------------------------
-- 0) 账号（示例名，部署时以实际环境变量为准）：
--    - 迁移账号（DDL）：crossborder_migrator  —— 运行 alembic upgrade（CREATE/ALTER/DROP）
--    - 运行账号（DML）：crossborder_app        —— 应用进程连接（仅逐表 DML，无 DDL）
--    DATABASE_URL 必须使用 crossborder_app，绝不用迁移账号。
-- ---------------------------------------------------------------------------

-- ---------------------------------------------------------------------------
-- 1) 运行账号：先清空历史宽权限，再逐表授予最小 DML（不含任何库级 UPDATE/DELETE）
-- ---------------------------------------------------------------------------
-- 清除该账号既有的全部权限与授权能力（若此前误授库级 ALL / db.* 宽权限）：
REVOKE ALL PRIVILEGES, GRANT OPTION FROM 'crossborder_app'@'%';

-- ---- 逐业务表最小 DML（禁止对 `crossborder`.* 做库级授权）----
-- 只读表（运行账号只需 SELECT）：
GRANT SELECT ON `crossborder`.`organizations`          TO 'crossborder_app'@'%';
GRANT SELECT ON `crossborder`.`organization_members`   TO 'crossborder_app'@'%';
GRANT SELECT ON `crossborder`.`users`                  TO 'crossborder_app'@'%';
GRANT SELECT ON `crossborder`.`licenses`               TO 'crossborder_app'@'%';
GRANT SELECT ON `crossborder`.`license_activations`    TO 'crossborder_app'@'%';
GRANT SELECT, INSERT, UPDATE, DELETE ON `crossborder`.`stores`               TO 'crossborder_app'@'%';
GRANT SELECT, INSERT, UPDATE, DELETE ON `crossborder`.`platform_accounts`    TO 'crossborder_app'@'%';
GRANT SELECT, INSERT, UPDATE, DELETE ON `crossborder`.`platform_credentials` TO 'crossborder_app'@'%';
GRANT SELECT, INSERT, UPDATE, DELETE ON `crossborder`.`oauth_states`         TO 'crossborder_app'@'%';
GRANT SELECT, INSERT, UPDATE, DELETE ON `crossborder`.`sync_jobs`            TO 'crossborder_app'@'%';
GRANT SELECT, INSERT, UPDATE, DELETE ON `crossborder`.`sync_cursors`         TO 'crossborder_app'@'%';
GRANT SELECT, INSERT, UPDATE, DELETE ON `crossborder`.`agent_tasks`          TO 'crossborder_app'@'%';
GRANT SELECT, INSERT, UPDATE, DELETE ON `crossborder`.`order_buyer_pii`      TO 'crossborder_app'@'%';
GRANT SELECT, INSERT, UPDATE, DELETE ON `crossborder`.`pii_dsr_requests`     TO 'crossborder_app'@'%';
GRANT SELECT, INSERT, UPDATE, DELETE ON `crossborder`.`approval_requests`    TO 'crossborder_app'@'%';

-- ---- 审计表：仅 SELECT + INSERT（禁止 UPDATE/DELETE，且不做库级授权）----
GRANT SELECT, INSERT ON `crossborder`.`audit_logs` TO 'crossborder_app'@'%';

-- 运行账号无 DDL：不授予 CREATE/ALTER/DROP/INDEX/REFERENCES 等任何 DDL 权限。

FLUSH PRIVILEGES;

-- ---------------------------------------------------------------------------
-- 2) 迁移账号：可 DDL（仅迁移流程使用；不得用于应用运行时连接）
--    DDL 权限只授给迁移账号，运行账号永不持有。
-- ---------------------------------------------------------------------------
-- GRANT CREATE, ALTER, DROP, INDEX, REFERENCES ON `crossborder`.* TO 'crossborder_migrator'@'%';
-- GRANT SELECT, INSERT, UPDATE, DELETE ON `crossborder`.* TO 'crossborder_migrator'@'%';
-- FLUSH PRIVILEGES;

-- ---------------------------------------------------------------------------
-- 3) 校验（部署后执行，确认运行账号对 audit_logs 无法 UPDATE/DELETE）
-- ---------------------------------------------------------------------------
-- SHOW GRANTS FOR 'crossborder_app'@'%';
-- 期望：不存在 `crossborder`.* 的 UPDATE/DELETE 库级授权；
--       audit_logs 行仅含 `SELECT, INSERT`。
--
-- 篡改应被拒（用运行账号执行，预期报错 ER_TABLEACCESS_DENIED_ERROR）：
--   UPDATE audit_logs SET detail = NULL WHERE id = 1;   -- 预期被拒绝
--   DELETE FROM audit_logs WHERE id = 1;                -- 预期被拒绝
