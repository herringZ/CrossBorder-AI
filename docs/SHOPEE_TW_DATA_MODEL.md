# Shopee 台湾站 · shop_type 数据模型设计（仅设计）

> 任务：P2-FIX-05（CTO）。本文为 **数据模型设计**（可含 Alembic 迁移草案），**不实现商品/订单同步**，不改现有已落地 schema（`shop_type` 为规划字段）。
> 关联：`app/models/store.py`、`app/models/platform.py`、[`DATABASE.md`](DATABASE.md)、[`SHOPEE_INTEGRATION.md`](SHOPEE_INTEGRATION.md)。

## 1. 目标
用 `shop_type` 区分店铺经营形态：**Local（本地店）** 与 **Cross Border（跨境店）**；通过 **capabilities（能力集）** 表达差异，避免在业务代码里到处 `if shop_type == ...`。仅模型设计。

## 2. 枚举
```python
class ShopType(str, enum.Enum):
    LOCAL = "local"
    CROSS_BORDER = "cross_border"
```
- 库内存 `VARCHAR(32)`（沿用本项目 `sa_enum(native_enum=False, create_constraint=False)` 约定），应用层枚举校验。
- 默认 `LOCAL`（新店未显式指定时保守取本地）。

## 3. Store 字段设计（规划，未落地）
| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `shop_type` | `ShopType`(VARCHAR32) | `NOT NULL DEFAULT 'local'`，索引 | 店铺经营形态；建店时确定，变更需审批（见下） |
| `region` | String(8) | 现有字段 | 站点/地区（TW 等） |

- 约束：`shop_type ∈ {local, cross_border}`（应用层校验；如需库级约束后续加 CHECK）。
- 变更约束：`shop_type` 影响履约/合规，**变更需走 ApprovalService（action=`store.shop_type.change`）+ 审计**（设计，不实现）。
- 索引：`ix_stores_shop_type`（按类型统计/筛选）。

## 4. 能力差异（capabilities 表达）
不在 Store 存一大列布尔，而用**能力注册表**由 `(platform, shop_type, granted scopes)` 计算：

```python
class Capability(str, enum.Enum):
    LOCAL_FULFILLMENT = "local_fulfillment"
    LOCAL_RETURN = "local_return"
    CROSS_BORDER_SHIPPING = "cross_border_shipping"
    CUSTOMS_DOCUMENTS = "customs_documents"
    OVERSEAS_WAREHOUSE = "overseas_warehouse"
    COD = "cod"

SHOP_TYPE_CAPABILITIES: dict[ShopType, set[Capability]] = {
    ShopType.LOCAL: {Capability.LOCAL_FULFILLMENT, Capability.LOCAL_RETURN, Capability.COD},
    ShopType.CROSS_BORDER: {Capability.CROSS_BORDER_SHIPPING, Capability.CUSTOMS_DOCUMENTS, Capability.OVERSEAS_WAREHOUSE},
}

def capabilities_for(platform, shop_type, granted_scopes) -> set[Capability]:
    base = SHOP_TYPE_CAPABILITIES.get(shop_type, set())
    # 再与平台实际授权 scope 求交（scope 映射另行确认）
    return set(base)
```
- 业务/同步逻辑应查询 `capabilities_for(...)` 决定可用功能，而非散落 `if`。
- **能力语义为内部抽象**；具体是否可用仍需以 Shopee 官方字段/权限为准（见 [`SHOPEE_INTEGRATION.md`](SHOPEE_INTEGRATION.md)，**NOT VERIFIED**）。

## 5. 与 Store / PlatformAccount 的关联
- `Store 1 — N PlatformAccount`（现有：`platform_accounts.store_id → stores.id`）。
- `shop_type` 位于 **Store**（店铺经营形态为店铺属性）。
- `PlatformAccount.account_type`（shop/merchant/partner）与 `store.shop_type` 需满足一致性规则：
  - 同一 Store 下的 PlatformAccount 必须与 `store.shop_type` 兼容；不一致则拒绝绑定（服务层校验，设计）。
  - 跨租户/跨店绑定禁止（沿用 TenantScopedRepository）。
- 可选：`PlatformAccount` 不重复存 `shop_type`，通过 `store.shop_type` 派生，避免双写不一致。

## 6. Alembic 迁移草案（DRAFT，未应用）
```python
# alembic/versions/0006_shop_type.py  (草案，勿直接应用，需评审)
revision = "0006_shop_type"
down_revision = "0005_buyer_pii"

def upgrade() -> None:
    with op.batch_alter_table("stores") as b:
        b.add_column(sa.Column(
            "shop_type",
            sa.Enum("local", "cross_border", name="shoptype", native_enum=False, length=32),
            nullable=False, server_default="local",
        ))
    op.create_index("ix_stores_shop_type", "stores", ["shop_type"], unique=False)
    # 数据回填：存量店铺按业务确认后 UPDATE（默认 local，需人工/脚本核对跨境店）

def downgrade() -> None:
    op.drop_index("ix_stores_shop_type", table_name="stores")
    with op.batch_alter_table("stores") as b:
        b.drop_column("shop_type")
```
> 说明：草案仅示意；真正落地需评审、数据回填方案、并遵守“改 DB 必须有迁移 + 真实执行”的规范。

## 7. 非目标 / 不做
- 不实现商品/订单同步、不实现 capability 计算服务、不实现 shop_type 变更审批（均后续）。
- 不改现有 `stores` 表结构（本轮仅设计文档）。

## 8. 未验证 / 待确认
- `Local / Cross Border` 在 **Shopee 官方**的具体字段/权限/履约差异：待官方开发者指南确认（NOT VERIFIED）。
- capability 到 Shopee scope 的映射：待 Platform 提供官方权限清单。
- 存量店铺 shop_type 回填规则：需业务确认。
