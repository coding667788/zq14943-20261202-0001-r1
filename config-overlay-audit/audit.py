# -*- coding: utf-8 -*-
"""
配置叠层发布差异核查器
======================

规则实现（与 task/PROMPT.txt 对应）：
  1. 三层覆盖：vendor -> region -> device(本机)，顺序合并。
     - 缺字段：上层不存在的键，下层继承当前已合并值。
     - 显式空值：设置中键存在且值为 null => 删除该键。
  2. 受保护键：仅 key_specs.authorized_layers 中的层可改。
     - 本机层写受保护键，若相对当前值属于“收紧”（tighten.direction），
       必须持有与 (设备,键) 匹配且未过期的票；否则分别记
       TICKET_EXPIRED / TICKET_MISSING。
     - 非收紧（放松/改写）一律 PROTECTED_UNAUTHORIZED。
  3. 每台设备形成合并视图后，才在“本设备内部”解析 {"$ref": 键}。
     - 目标不存在 => REF_DANGLING（删除造成引用失效）
     - 成环（含自环）=> REF_CYCLE
     - 解析后值类型与本键规格不符 => REF_TYPE_MISMATCH
     - 以上键及其（传递）引用者全部不可发布。
  4. 以“可发布最终视图”对照上一版基线，再与发布声明核对：
     - 真实差异 TRUE_CHANGE / TRUE_DELETION
     - 提报遗漏 OMISSION（真实差异但声明未提）
     - 虚假变更 FALSE_CHANGE（声明声称变化但实际未变/不可发布/被拒）

用法：
  python -I -B audit.py <input.json> [--out-dir DIR]
输出：Markdown 报告（stdout + 文件）与机器可读 JSON。
"""
import argparse
import json
import sys
from datetime import datetime, timezone

# 错误类别固定排序（输出排序第三键）
CATEGORY_ORDER = [
    "PROTECTED_UNAUTHORIZED",
    "TICKET_EXPIRED",
    "TICKET_MISSING",
    "REF_CYCLE",
    "REF_DANGLING",
    "REF_TYPE_MISMATCH",
    "WRITE_TYPE_MISMATCH",
    "TRUE_CHANGE",
    "TRUE_DELETION",
    "OMISSION",
    "FALSE_CHANGE",
]
CATEGORY_RANK = {c: i for i, c in enumerate(CATEGORY_ORDER)}

LAYER_LABEL = {"vendor": "厂商层", "region": "区域层", "device": "本机层"}


# ---------------- 基础工具 ----------------

def parse_ts(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(timezone.utc)


def type_name(spec_type, value):
    return spec_type


def type_ok(spec_type, value):
    """bool 不是 number；严格按 key_specs.type 校验。"""
    if spec_type == "boolean":
        return isinstance(value, bool)
    if spec_type == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if spec_type == "string":
        return isinstance(value, str)
    if spec_type == "object":
        return isinstance(value, dict)
    return False


def is_ref(v):
    return isinstance(v, dict) and isinstance(v.get("$ref"), str) and len(v) == 1


def is_tightened(spec, old, new):
    """本机写入是否属于规格定义的收紧方向。"""
    d = spec.get("tighten", {}).get("direction")
    if d is None or not type_ok("number", old) or not type_ok("number", new):
        return False
    return new < old if d == "min" else new > old if d == "max" else False


# ---------------- 三层合并 ----------------

def merge_device(device_id, device_cfg, data, now):
    """返回 merged(键->原始值), source(键->层), rejections(拒绝记录)。"""
    specs, tickets = data["key_specs"], data["tickets"]
    merged, source, rejections = {}, {}, []
    deleted_by = {}       # 被显式空值删除的键 -> 执行删除的层（保留证据）

    def apply(layer_name, settings):
        for key, value in settings.items():
            spec = specs.get(key)
            if spec is None:
                rejections.append((key, "WRITE_TYPE_MISMATCH",
                                   "%s：未知键，规格表中不存在" % LAYER_LABEL[layer_name]))
                continue

            # 显式空值 = 删除（记录执行删除的层作为来源证据）
            if value is None:
                merged.pop(key, None)
                source.pop(key, None)
                deleted_by[key] = layer_name
                continue

            # 受保护键授权检查（vendor 是根层，规格默认授权）
            if spec.get("protected") and layer_name not in spec.get("authorized_layers", ["vendor"]):
                if layer_name == "device" and is_tightened(spec, merged.get(key), value):
                    hit = next((t for t in tickets
                                if t["device"] == device_id and t["key"] == key), None)
                    if hit is None:
                        rejections.append((key, "TICKET_MISSING",
                                           "本机收紧 %s：无匹配票据" % key))
                        continue
                    if parse_ts(hit["expires_at"]) < now:
                        rejections.append((key, "TICKET_EXPIRED",
                                           "本机收紧 %s：票据 %s 已于 %s 过期"
                                           % (key, hit["id"], hit["expires_at"])))
                        continue
                    # 有效票据：放行，来源仍记本机层
                else:
                    rejections.append((key, "PROTECTED_UNAUTHORIZED",
                                       "%s 无权修改受保护键 %s（授权层：%s）"
                                       % (LAYER_LABEL[layer_name], key,
                                          "/".join(spec.get("authorized_layers", [])))))
                    continue

            # 字面量类型校验（引用对象留给解析阶段）
            if not is_ref(value) and not type_ok(spec["type"], value):
                rejections.append((key, "WRITE_TYPE_MISMATCH",
                                   "%s 写入值类型与规格 %s 不符"
                                   % (LAYER_LABEL[layer_name], spec["type"])))
                continue

            merged[key] = value
            source[key] = layer_name

    apply("vendor", data["layers"]["vendor"]["settings"])
    region_id = device_cfg.get("region")
    if region_id:
        apply("region", data["layers"]["regions"][region_id]["settings"])
    apply("device", device_cfg["settings"])
    return merged, source, rejections, deleted_by


# ---------------- 引用解析（设备内闭包） ----------------

def resolve_refs(merged, specs):
    """
    每个键至多一条出边（字面量无出边，$ref 有一条），整体是函数图。
    从每个未决节点沿出边行走，终止条件只有四种：
      a) 字面量终点；b) 目标缺失(REF_DANGLING)；
      c) 到达已决节点（复用结论）；d) 回到本次路径上的节点(REF_CYCLE)。
    阻断结论沿引用边反向传播，覆盖“相关键及其引用者”。
    返回 key -> (ok?, reason, resolved, 证据链 token 列表)。
    """
    result = {}

    for root in merged:
        if root in result:
            continue
        path, pos = [], {}
        cur = root
        while cur in merged and cur not in pos and cur not in result:
            pos[cur] = len(path)
            path.append(cur)
            cur = merged[cur]["$ref"] if is_ref(merged[cur]) else None

        # 1) 先给终止点一个结论
        if cur is None:
            end = path[-1]                       # 字面量终点
            result[end] = (True, None, merged[end], [end])
        elif cur not in merged:
            dangler = path[-1]                   # 指向缺失目标的引用键
            result[dangler] = (False, "REF_DANGLING", None,
                               [dangler, "->", cur, "（目标缺失/已被删除）"])
        elif cur in pos:
            cyc = path[pos[cur]:]                # 环上节点，顺序即引用顺序
            for i, node in enumerate(cyc):
                rotated = cyc[i:] + cyc[:i] + [cyc[i]]
                chain = []
                for j, tok in enumerate(rotated):
                    if j:
                        chain.append("->")
                    chain.append(tok)
                chain[-1] = chain[-1] + "（成环）"
                result[node] = (False, "REF_CYCLE", None, chain)
        # cur in result 的情况：终止点结论已存在，直接复用

        # 2) 沿路径反向传播（跳过已在成环阶段定案的环上节点）
        for node in reversed(path):
            if node in result:
                continue
            target = merged[node]["$ref"]
            if target not in result:
                continue                          # 理论不会发生
            t_ok, t_reason, t_val, t_chain = result[target]
            if not t_ok:
                result[node] = (False, t_reason, None, [node, "->"] + t_chain)
            elif not type_ok(specs[node]["type"], t_val):
                result[node] = (False, "REF_TYPE_MISMATCH", None,
                                [node, "->"] + t_chain +
                                ["（目标值 %r 类型 %s ≠ 本键规格 %s）"
                                 % (t_val, type(t_val).__name__,
                                    specs[node]["type"])])
            else:
                result[node] = (True, None, t_val, [node, "->"] + t_chain)
    return result


# ---------------- 差异与声明核对 ----------------

def reconcile(device_id, merged, source, deleted_by, status, baseline, claims):
    published = {k: r[2] for k, r in status.items() if r[0]}
    findings = []

    # 真实差异（对照基线，只认可发布视图中的值）
    for key in sorted(set(published) | set(baseline)):
        if key not in merged:                       # 显式删除且未被再加回
            if key in baseline:
                findings.append((device_id, key, "TRUE_DELETION",
                                 "基线有值 %r，已被显式空值删除" % baseline[key],
                                 deleted_by.get(key, "—")))
        elif key not in baseline:
            findings.append((device_id, key, "TRUE_CHANGE",
                             "新增可发布键 = %r" % published[key],
                             source.get(key, "—")))
        elif published[key] != baseline[key]:
            findings.append((device_id, key, "TRUE_CHANGE",
                             "%r -> %r" % (baseline[key], published[key]),
                             source.get(key, "—")))

    claimed_keys = {c["key"] for c in claims}

    # 提报遗漏：真实差异但声明完全没提该键
    for dev, key, cat, detail, src in findings:
        if cat in ("TRUE_CHANGE", "TRUE_DELETION") and key not in claimed_keys:
            findings.append((device_id, key, "OMISSION",
                             "真实差异存在但发布声明未提报该键", src))

    # 虚假变更：逐条核对声明
    for c in claims:
        key = c["key"]
        if c.get("claimed_deleted"):
            if key in merged:
                cur = status.get(key)
                why = "键仍存在" + ("（且引用不可发布）" if cur and not cur[0] else "")
                findings.append((device_id, key, "FALSE_CHANGE",
                                 "声称已删除，实际%s" % why, source.get(key, "—")))
            continue

        if c.get("claimed_published"):
            cur = status.get(key)
            if cur is None:
                findings.append((device_id, key, "FALSE_CHANGE",
                                 "声称可发布，实际该键不存在（已删除）", "—"))
            elif not cur[0]:
                findings.append((device_id, key, "FALSE_CHANGE",
                                 "声称可发布，实际被 %s 阻断；证据链：%s"
                                 % (cur[1], " ".join(map(str, cur[3]))),
                                 source.get(key, "—")))
            continue

        if "claimed_value" in c:
            cur = status.get(key)
            if cur is None:
                findings.append((device_id, key, "FALSE_CHANGE",
                                 "声称改为 %r，实际键已删除" % c["claimed_value"], "—"))
            elif not cur[0]:
                findings.append((device_id, key, "FALSE_CHANGE",
                                 "声称改为 %r，实际被 %s 阻断不可发布；证据链：%s"
                                 % (c["claimed_value"], cur[1],
                                    " ".join(map(str, cur[3]))),
                                 source.get(key, "—")))
            elif cur[2] != c["claimed_value"]:
                findings.append((device_id, key, "FALSE_CHANGE",
                                 "声称 %r，实际可发布值 %r"
                                 % (c["claimed_value"], cur[2]),
                                 source.get(key, "—")))
    return published, findings


# ---------------- 报告 ----------------

def render_markdown(data, per_device, all_findings, limits):
    p = []
    p.append("# 配置叠层发布差异核查报告\n")
    p.append("核查时点：%s\n" % data["as_of"])

    total = sum(len(v["merged"]) + len(v["rejections"])
                for v in per_device.values())
    # 规模口径：所有层出现过的设置条目数（含被拒/删除）
    n_settings = 0
    n_settings += len(data["layers"]["vendor"]["settings"])
    for r in data["layers"]["regions"].values():
        n_settings += len(r["settings"])
    for d in data["layers"]["devices"].values():
        n_settings += len(d["settings"])
    p.append("## 0. 样表规模校验\n")
    p.append("| 维度 | 实际 | 上限 | 结论 |")
    p.append("|---|---|---|---|")
    p.append("| 设备 | %d | %d | %s |" % (len(per_device), limits["max_devices"],
          "OK" if len(per_device) <= limits["max_devices"] else "超限"))
    p.append("| 键（规格表） | %d | %d | %s |" % (len(data["key_specs"]),
          limits["max_keys"],
          "OK" if len(data["key_specs"]) <= limits["max_keys"] else "超限"))
    p.append("| 设置条目（三层累计，含删除/被拒） | %d | %d | %s |\n"
             % (n_settings, limits["max_settings"],
                "OK" if n_settings <= limits["max_settings"] else "超限"))

    for dev in sorted(per_device):
        v = per_device[dev]
        p.append("## 设备 %s（区域 %s）\n" % (dev, v["region"]))
        p.append("### 合并视图（含来源层；null 删除不显示）\n")
        p.append("| 键 | 合并后原始值 | 来源层 |")
        p.append("|---|---|---|")
        for key in sorted(v["merged"]):
            raw = json.dumps(v["merged"][key], ensure_ascii=False)
            p.append("| %s | `%s` | %s |" % (key, raw, LAYER_LABEL[v["source"][key]]))
        p.append("")

        if v["deleted_by"]:
            p.append("### 显式空值删除记录\n")
            p.append("| 键 | 删除执行层 |")
            p.append("|---|---|")
            for key in sorted(v["deleted_by"]):
                p.append("| %s | %s |" % (key, LAYER_LABEL[v["deleted_by"][key]]))
            p.append("")

        if v["rejections"]:
            p.append("### 受保护键 / 写入拒绝记录\n")
            p.append("| 键 | 错误类别 | 说明 |")
            p.append("|---|---|---|")
            for key, cat, detail in sorted(v["rejections"],
                                           key=lambda x: (x[0], CATEGORY_RANK[x[1]])):
                p.append("| %s | %s | %s |" % (key, cat, detail))
            p.append("")

        p.append("### 引用解析与可发布性\n")
        p.append("| 键 | 状态 | 类别 | 解析后值 | 证据 |")
        p.append("|---|---|---|---|---|")
        for key in sorted(v["status"]):
            ok, reason, resolved, chain = v["status"][key]
            p.append("| %s | %s | %s | %s | %s |" % (
                key, "可发布" if ok else "不可发布",
                "—" if ok else reason,
                "`%s`" % json.dumps(resolved, ensure_ascii=False) if ok else "—",
                " ".join(map(str, chain)) if is_ref(v["merged"][key]) else "字面量"))
        p.append("")

        p.append("### 可发布最终视图（差异核查基准）\n")
        p.append("```json")
        p.append(json.dumps(v["published"], ensure_ascii=False, indent=2, sort_keys=True))
        p.append("```\n")

    p.append("## 差异核查总表（按 设备 → 键 → 错误类别 排序）\n")
    p.append("| 设备 | 键 | 类别 | 含义/证据 | 来源层 |")
    p.append("|---|---|---|---|---|")
    for dev, key, cat, detail, src in sorted(
            all_findings, key=lambda x: (x[0], x[1], CATEGORY_RANK[x[2]])):
        p.append("| %s | %s | %s | %s | %s |"
                 % (dev, key, cat, detail, LAYER_LABEL.get(src, src)))
    p.append("")

    p.append("## 类别汇总\n")
    counts = {}
    for _, _, cat, _, _ in all_findings:
        counts[cat] = counts.get(cat, 0) + 1
    p.append("| 类别 | 条数 |")
    p.append("|---|---|")
    for cat in CATEGORY_ORDER:
        if cat in counts:
            p.append("| %s | %d |" % (cat, counts[cat]))
    return "\n".join(p) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("input")
    ap.add_argument("--out-dir", default=None)
    args = ap.parse_args()

    with open(args.input, "r", encoding="utf-8") as f:
        data = json.load(f)
    now = parse_ts(data["as_of"])

    per_device, all_findings = {}, []
    for dev, cfg in data["layers"]["devices"].items():
        merged, source, rejections, deleted_by = merge_device(dev, cfg, data, now)
        status = resolve_refs(merged, data["key_specs"])
        published, findings = reconcile(
            dev, merged, source, deleted_by, status,
            data["baseline"].get(dev, {}),
            data["release_statement"].get(dev, []))
        all_findings.extend(findings)
        per_device[dev] = {"region": cfg.get("region", "—"), "merged": merged,
                           "source": source, "deleted_by": deleted_by,
                           "rejections": rejections,
                           "status": status, "published": published}

    report = render_markdown(data, per_device, all_findings, data["limit_hint"])
    sys.stdout.write(report)

    if args.out_dir:
        import os
        os.makedirs(args.out_dir, exist_ok=True)
        with open(os.path.join(args.out_dir, "audit_report.md"), "w",
                  encoding="utf-8") as f:
            f.write(report)
        machine = {
            dev: {
                "merged": v["merged"],
                "source_layer": v["source"],
                "rejections": [
                    {"key": k, "category": c, "detail": d}
                    for k, c, d in v["rejections"]],
                "ref_status": {
                    k: {"publishable": r[0], "reason": r[1],
                        "resolved": r[2], "evidence": r[3]}
                    for k, r in v["status"].items()},
                "published_view": v["published"],
            } for dev, v in per_device.items()}
        machine["findings"] = [
            {"device": d, "key": k, "category": c, "detail": t, "source_layer": s}
            for d, k, c, t, s in sorted(
                all_findings, key=lambda x: (x[0], x[1], CATEGORY_RANK[x[2]]))]
        with open(os.path.join(args.out_dir, "audit_result.json"), "w",
                  encoding="utf-8") as f:
            json.dump(machine, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
