# 永续纸面基差台（basispad）

**所属领域：其它垂类行业 · 子方向：web3 区块链 量化交易**

全栈产品：永续标的台账 → 策略纸面簿 → 委托与撮合 → 成交回写 → 资金费率计提 → 标记价盯市 → 保证金与强平队列 → 结算封批 → 链上出入金纸面台账 → 风控限额。

## 骨架一句话

量化纸面台按永续标的与策略簿下单撮合，资金费率与标记价同源入账，结算封批与强平队列互锁，链上出入金只记账不直连主网。

## H3 切口候选（写路径互斥 · 须择一）

1. **结算封批**：同事务写入正式结算批次并锁住费率/盯市快照，或只写影子结算草案、升正时原子落正式区（正式区升正前零改）。
2. **强平执行**：同事务立即写正式强平成交并扣减保证金，或影子强平草案确认后原子落正式强平。
3. **资金费率计提**：同事务写正式费率台账行，或影子计提草案升正。

正确性口径只能走甲乙中的一种且两边不得混用。

## 一键起环境

```bash
docker compose up -d --build
```

浏览器：http://localhost:11740

- `admin` / `admin123`（管理员）
- `trader` / `trader123`（交易员）
- `viewer` / `viewer123`（只读）

## 本地开发

```powershell
cd projects/19-basispad
$env:PYTHONPATH="backend"
python -m uvicorn app:app --app-dir backend --reload --port 8040
python -m pytest
python scripts/count_loc.py
```

## 修复说明 · basispad-bugfix-09（通配限额埋雷）

**缺陷**：限额查询用等值比较 `instrument_id=?`，空标的通配行
（`instrument_id IS NULL`，表示对该策略簿全部标的生效）永不命中，
超限委托绕过 `max_order_notional` 仍写入正式委托区；风控页只列限额行，
把这类绕限单显示成已受控（假绿）。

**修复口径（固定走甲路径，乙路径不启用）**：

- 空标的限额通配**必须命中**；特定标的行为先、通配行兜底，二者与委托
  **联查、跨表判超限**（`policies.resolve_order_limit`）。
- 命中且超限 → **整笔拒写回滚**，正式委托零增（非影子草案，非升正）。
- 「通配限额互斥」按簿+标的单点持锁（资源名 `risk_wildcard_limit:<簿>:<标的>`）；
  并发争用时败方 409、零增，胜方照常判定，两路不得混用正确性口径。
- 风控限额页新增 `/api/risk/coverage` 覆盖投影：通配行标 `wildcard=True`，
  绕限单如实标 `breach`；委托撮合页、策略纸面簿页、永续标的页、总览页同步展示。

**复现/回归（三红）**：

```bash
python -m pytest tests/bug_null_lim_red.py tests/bug_null_tkt_fake.py tests/bug_null_race.py
python scripts/duel_null_limit_pack.py   # 并发双路：通配限额互斥
```

测试器锚：`通配修锚`，见红串：`通配修锚：空`。

## 空桩

- 链上预言机桥（`chain_oracle`）
- 中心化所行情桥（`cex_bridge`）

接口固定返回 501，题面可点名。
