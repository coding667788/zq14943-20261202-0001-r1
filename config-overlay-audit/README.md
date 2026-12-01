# 配置叠层发布差异核查

## 1. 问题与判定规则（形式化）

输入为三层设置，按 **厂商层 vendor → 区域层 region → 本机层 device** 顺序覆盖，逐键处理：

| 情形 | 处理 |
|---|---|
| 本层不含该键 | 继承当前已合并值，来源层不变（**缺字段继承**） |
| 本层键值为 `null`（显式空值） | 删除该键；记录执行删除的层；下层可再加回 |
| 本层给出新值且通过校验 | 覆盖，来源层记为本层 |

**受保护键**（`key_specs.protected=true`）：

1. 仅 `authorized_layers` 中的层可改，越权写入记 `PROTECTED_UNAUTHORIZED`，该写入丢弃。
2. 本机层若相对当前值构成规格定义的**收紧**（`tighten.direction=min` 即调小，`max` 即调大），必须持有与 `(设备,键)` 匹配的票：
   - 无票 → `TICKET_MISSING`；票的 `expires_at < 核查时点` → `TICKET_EXPIRED`；
   - 有效票放行，来源仍记本机层。
3. 本机的放松/改写不属于收紧，一律按越权处理。

**引用解析**（`{"$ref": "键名"}`）：必须先完成整台设备的三层合并，再在**本设备视图内**解析，不跨设备。

- 目标键不存在（含被显式空值删除）→ `REF_DANGLING`；
- 引用成环（含自环）→ 环上每个键 `REF_CYCLE`；
- 目标成功解析但值类型与本键 `type` 不符 → `REF_TYPE_MISMATCH`；
- 上述键**及其全部（传递）引用者**均不可发布，阻断结论沿引用边反向传播，根因类别与完整引用链作为证据保留。

**差异核查**：以每台设备的**可发布最终视图**对照基线 `baseline`，再逐条核对发布声明：

- 可发布值 ≠ 基线值 → `TRUE_CHANGE`；基线有、视图无 → `TRUE_DELETION`；
- 真实差异存在但声明未提该键 → `OMISSION`（提报遗漏）；
- 声明声称的值/删除/可发布与核查结论不符 → `FALSE_CHANGE`（虚假变更，附拒绝类别或引用证据）。

输出排序键固定为 **设备 → 键 → 错误类别**（类别顺序见 `audit.py:CATEGORY_ORDER`）。

## 2. 样表设计（卡在上限：3 设备 / 8 键 / 18 设置）

18 条设置分布：厂商层 6 + R-East 区域层 2 + R-West 区域层 0 + 本机层 D1×5、D2×2、D3×3。

| 要求覆盖的边界 | 落点 |
|---|---|
| 删除造成引用失效 | D1 本机 `svc.endpoint=null` 删除，同机 `svc.alias` 引用它 → `REF_DANGLING` |
| 票据过期 | D1 本机收紧 `sec.audit_level`（3→4，max 方向），票 T-1002 已于 2025-11-30 过期 → `TICKET_EXPIRED` |
| 票据有效（对照） | D1 本机收紧 `sec.max_session`（20→12），票 T-1001 有效至 2026-12-31 → 放行，但声明漏报 → `OMISSION` |
| 越权改受保护键 | D1 本机把 `net.mtu` 1400 改成 9000（调大=放松），无授权 → `PROTECTED_UNAUTHORIZED` |
| 类型不符 | D2 `svc.alias`(string) 引用 `net.timeout`(number=60) → `REF_TYPE_MISMATCH` |
| 引用成环（自环+环外引用者） | D3 `svc.loop_a` 自环；`svc.alias → svc.loop_a` 传递性阻断，均 `REF_CYCLE` |
| 不同设备同名键各自处理 | `svc.alias` 在 D1/D2/D3 分别为悬空、类型不符、成环，三机结论互不影响 |
| 显式删除 | D1 `svc.endpoint` → `TRUE_DELETION`，且声明的“已删除”属实（不算虚假） |
| 虚假变更三种形态 | 被拒写入仍声称生效（D1 两键）、不可发布仍声称可发布（三机引用键）、无变化声称有调整（D1 `net.timeout` 声明带 note） |

> 说明：D1 声明中 `net.timeout=30` 的“无变化声称”经核对与可发布值一致，属**诚实但无差异**的条目，不计入 `FALSE_CHANGE`；虚假变更只统计与真值冲突的声称。这一边界在报告中通过“未出现在差异总表”体现。

## 3. 四键手工展开（D1，逐步可复核）

以 D1（R-East）为例，手工追踪四个代表性键。

### 键 1：`net.mtu`（受保护，number，收紧方向 min，授权层 vendor/region）

```
厂商层:  1500                          → 合并=1500        来源=厂商层
区域层:  1400（授权层写入，放行）        → 合并=1400        来源=区域层
本机层:  9000（受保护键）
         本机不在授权层；1400→9000 是调大，与 min 收紧方向相反 → 非收紧
         => PROTECTED_UNAUTHORIZED，写入丢弃，合并保持 1400
引用解析: 字面量，可发布 = 1400
基线 1500 → 真值 1400：TRUE_CHANGE（来源：区域层）
声明声称 9000：与真值冲突 → FALSE_CHANGE
```

### 键 2：`sec.audit_level`（受保护，number，收紧方向 max）

```
厂商层:  2           → 合并=2   来源=厂商层
区域层:  3（授权）    → 合并=3   来源=区域层
本机层:  4           → 受保护；3→4 调大 = max 方向收紧 → 查票
         票 T-1002 匹配(D1, sec.audit_level)，expires 2025-11-30 < 2026-12-02
         => TICKET_EXPIRED，写入丢弃，合并保持 3
引用解析: 字面量，可发布 = 3
基线 2 → 真值 3：TRUE_CHANGE（来源：区域层）
声明声称 4：FALSE_CHANGE（证据：TICKET_EXPIRED / T-1002）
```

对照：`sec.max_session` 走同一流程，20→12（min 收紧），T-1001 有效 → 本机层写入**放行**，可发布 12，真实差异但声明未提 → `OMISSION`。

### 键 3：`svc.endpoint`（普通 string，显式空值删除）

```
厂商层: "https://v.example/api"   → 合并=该字符串  来源=厂商层
区域层: 无该键                     → 继承
本机层: null（键存在、值为 null）   => 删除，deleted_by=本机层
最终视图不含 svc.endpoint
基线有值、视图无键：TRUE_DELETION（来源：本机层）
声明声称“已删除”：与真值一致，不产生 FALSE_CHANGE
```

### 键 4：`svc.alias`（普通 string，引用键；验证删除造成引用失效 + 同名键隔离）

```
D1 本机层: svc.alias = {"$ref": "svc.endpoint"}
合并阶段先不解析引用，原始值保留为 $ref 对象，来源=本机层
解析阶段（D1 视图内）:
  目标 svc.endpoint 已被键3的显式空值删除，视图中不存在
  => REF_DANGLING，证据链 svc.alias -> svc.endpoint（目标缺失/已被删除）
  svc.alias 不可发布，且任何引用 svc.alias 的键会被传递性阻断（本例无）
基线无 svc.alias，视图中不可发布：无 TRUE_CHANGE
声明声称“可发布”：FALSE_CHANGE（附 REF_DANGLING 证据链）

同名键隔离（同一规格 svc.alias:string，三机各自解析）:
  D2: svc.alias -> net.timeout(60, int)  类型不符 => REF_TYPE_MISMATCH
  D3: svc.alias -> svc.loop_a -> svc.loop_a（自环）=> REF_CYCLE
  三机结论不同且互不影响，引用从不跨设备查找。
```

## 4. 运行方式

```powershell
# 数据是不可信输入：从独立目录运行，-I 隔离模式 + -B 不写字节码
cd .runtime-tmp
python -I -B ..\config-overlay-audit\audit.py ..\config-overlay-audit\sample_input.json `
        --out-dir ..\config-overlay-audit\out
```

产物：

- `out/audit_report.md`：人读报告（规模校验、每机合并视图/删除记录/拒绝记录/引用解析表/可发布视图、差异总表、类别汇总）；
- `out/audit_result.json`：机读结果，含每键来源层、拒绝记录、引用状态与证据链、全部 findings。

边界行为回归测试（14 项断言，独立构造数据，不依赖样表）：

```powershell
python -I -B .runtime-tmp\test_audit.py
# ALL 14 ASSERTIONS PASSED
```

## 5. 文件清单

| 文件 | 作用 |
|---|---|
| `sample_input.json` | 样表输入（规格/票据/三层设置/基线/发布声明），恰好 3×8×18 |
| `audit.py` | 核查器，仅用 Python 标准库，约 300 行 |
| `out/audit_report.md` | 本次核查报告 |
| `out/audit_result.json` | 本次机读结果 |
| `../.runtime-tmp/test_audit.py` | 边界断言测试 |

## 6. 本次核查结论摘要

- 真实差异：`TRUE_CHANGE` 7 条、`TRUE_DELETION` 1 条；
- 提报遗漏 `OMISSION` 3 条：D1 `sec.max_session`、D2 `net.mtu`、D2 `sec.audit_level`；
- 虚假变更 `FALSE_CHANGE` 6 条：2 条受保护写入被拒仍声称生效，4 条引用键不可发布仍声称可发布；
- 阻断类别分布：`PROTECTED_UNAUTHORIZED` 1、`TICKET_EXPIRED` 1、`REF_DANGLING` 1、`REF_TYPE_MISMATCH` 1、`REF_CYCLE` 2。
