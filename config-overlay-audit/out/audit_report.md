# 配置叠层发布差异核查报告

核查时点：2026-12-02T00:00:00Z

## 0. 样表规模校验

| 维度 | 实际 | 上限 | 结论 |
|---|---|---|---|
| 设备 | 3 | 3 | OK |
| 键（规格表） | 8 | 8 | OK |
| 设置条目（三层累计，含删除/被拒） | 18 | 18 | OK |

## 设备 D1（区域 R-East）

### 合并视图（含来源层；null 删除不显示）

| 键 | 合并后原始值 | 来源层 |
|---|---|---|
| feature.flag | `false` | 厂商层 |
| net.mtu | `1400` | 区域层 |
| net.timeout | `30` | 厂商层 |
| sec.audit_level | `3` | 区域层 |
| sec.max_session | `12` | 本机层 |
| svc.alias | `{"$ref": "svc.endpoint"}` | 本机层 |

### 显式空值删除记录

| 键 | 删除执行层 |
|---|---|
| svc.endpoint | 本机层 |

### 受保护键 / 写入拒绝记录

| 键 | 错误类别 | 说明 |
|---|---|---|
| net.mtu | PROTECTED_UNAUTHORIZED | 本机层 无权修改受保护键 net.mtu（授权层：vendor/region） |
| sec.audit_level | TICKET_EXPIRED | 本机收紧 sec.audit_level：票据 T-1002 已于 2025-11-30T23:59:59Z 过期 |

### 引用解析与可发布性

| 键 | 状态 | 类别 | 解析后值 | 证据 |
|---|---|---|---|---|
| feature.flag | 可发布 | — | `false` | 字面量 |
| net.mtu | 可发布 | — | `1400` | 字面量 |
| net.timeout | 可发布 | — | `30` | 字面量 |
| sec.audit_level | 可发布 | — | `3` | 字面量 |
| sec.max_session | 可发布 | — | `12` | 字面量 |
| svc.alias | 不可发布 | REF_DANGLING | — | svc.alias -> svc.endpoint （目标缺失/已被删除） |

### 可发布最终视图（差异核查基准）

```json
{
  "feature.flag": false,
  "net.mtu": 1400,
  "net.timeout": 30,
  "sec.audit_level": 3,
  "sec.max_session": 12
}
```

## 设备 D2（区域 R-East）

### 合并视图（含来源层；null 删除不显示）

| 键 | 合并后原始值 | 来源层 |
|---|---|---|
| feature.flag | `false` | 厂商层 |
| net.mtu | `1400` | 区域层 |
| net.timeout | `60` | 本机层 |
| sec.audit_level | `3` | 区域层 |
| sec.max_session | `20` | 厂商层 |
| svc.alias | `{"$ref": "net.timeout"}` | 本机层 |
| svc.endpoint | `"https://v.example/api"` | 厂商层 |

### 引用解析与可发布性

| 键 | 状态 | 类别 | 解析后值 | 证据 |
|---|---|---|---|---|
| feature.flag | 可发布 | — | `false` | 字面量 |
| net.mtu | 可发布 | — | `1400` | 字面量 |
| net.timeout | 可发布 | — | `60` | 字面量 |
| sec.audit_level | 可发布 | — | `3` | 字面量 |
| sec.max_session | 可发布 | — | `20` | 字面量 |
| svc.alias | 不可发布 | REF_TYPE_MISMATCH | — | svc.alias -> net.timeout （目标值 60 类型 int ≠ 本键规格 string） |
| svc.endpoint | 可发布 | — | `"https://v.example/api"` | 字面量 |

### 可发布最终视图（差异核查基准）

```json
{
  "feature.flag": false,
  "net.mtu": 1400,
  "net.timeout": 60,
  "sec.audit_level": 3,
  "sec.max_session": 20,
  "svc.endpoint": "https://v.example/api"
}
```

## 设备 D3（区域 R-West）

### 合并视图（含来源层；null 删除不显示）

| 键 | 合并后原始值 | 来源层 |
|---|---|---|
| feature.flag | `true` | 本机层 |
| net.mtu | `1500` | 厂商层 |
| net.timeout | `30` | 厂商层 |
| sec.audit_level | `2` | 厂商层 |
| sec.max_session | `20` | 厂商层 |
| svc.alias | `{"$ref": "svc.loop_a"}` | 本机层 |
| svc.endpoint | `"https://v.example/api"` | 厂商层 |
| svc.loop_a | `{"$ref": "svc.loop_a"}` | 本机层 |

### 引用解析与可发布性

| 键 | 状态 | 类别 | 解析后值 | 证据 |
|---|---|---|---|---|
| feature.flag | 可发布 | — | `true` | 字面量 |
| net.mtu | 可发布 | — | `1500` | 字面量 |
| net.timeout | 可发布 | — | `30` | 字面量 |
| sec.audit_level | 可发布 | — | `2` | 字面量 |
| sec.max_session | 可发布 | — | `20` | 字面量 |
| svc.alias | 不可发布 | REF_CYCLE | — | svc.alias -> svc.loop_a -> svc.loop_a（成环） |
| svc.endpoint | 可发布 | — | `"https://v.example/api"` | 字面量 |
| svc.loop_a | 不可发布 | REF_CYCLE | — | svc.loop_a -> svc.loop_a（成环） |

### 可发布最终视图（差异核查基准）

```json
{
  "feature.flag": true,
  "net.mtu": 1500,
  "net.timeout": 30,
  "sec.audit_level": 2,
  "sec.max_session": 20,
  "svc.endpoint": "https://v.example/api"
}
```

## 差异核查总表（按 设备 → 键 → 错误类别 排序）

| 设备 | 键 | 类别 | 含义/证据 | 来源层 |
|---|---|---|---|---|
| D1 | net.mtu | TRUE_CHANGE | 1500 -> 1400 | 区域层 |
| D1 | net.mtu | FALSE_CHANGE | 声称 9000，实际可发布值 1400 | 区域层 |
| D1 | sec.audit_level | TRUE_CHANGE | 2 -> 3 | 区域层 |
| D1 | sec.audit_level | FALSE_CHANGE | 声称 4，实际可发布值 3 | 区域层 |
| D1 | sec.max_session | TRUE_CHANGE | 20 -> 12 | 本机层 |
| D1 | sec.max_session | OMISSION | 真实差异存在但发布声明未提报该键 | 本机层 |
| D1 | svc.alias | FALSE_CHANGE | 声称可发布，实际被 REF_DANGLING 阻断；证据链：svc.alias -> svc.endpoint （目标缺失/已被删除） | 本机层 |
| D1 | svc.endpoint | TRUE_DELETION | 基线有值 'https://v.example/api'，已被显式空值删除 | 本机层 |
| D2 | net.mtu | TRUE_CHANGE | 1500 -> 1400 | 区域层 |
| D2 | net.mtu | OMISSION | 真实差异存在但发布声明未提报该键 | 区域层 |
| D2 | net.timeout | TRUE_CHANGE | 30 -> 60 | 本机层 |
| D2 | sec.audit_level | TRUE_CHANGE | 2 -> 3 | 区域层 |
| D2 | sec.audit_level | OMISSION | 真实差异存在但发布声明未提报该键 | 区域层 |
| D2 | svc.alias | FALSE_CHANGE | 声称可发布，实际被 REF_TYPE_MISMATCH 阻断；证据链：svc.alias -> net.timeout （目标值 60 类型 int ≠ 本键规格 string） | 本机层 |
| D3 | feature.flag | TRUE_CHANGE | False -> True | 本机层 |
| D3 | svc.alias | FALSE_CHANGE | 声称可发布，实际被 REF_CYCLE 阻断；证据链：svc.alias -> svc.loop_a -> svc.loop_a（成环） | 本机层 |
| D3 | svc.loop_a | FALSE_CHANGE | 声称可发布，实际被 REF_CYCLE 阻断；证据链：svc.loop_a -> svc.loop_a（成环） | 本机层 |

## 类别汇总

| 类别 | 条数 |
|---|---|
| TRUE_CHANGE | 7 |
| TRUE_DELETION | 1 |
| OMISSION | 3 |
| FALSE_CHANGE | 6 |
