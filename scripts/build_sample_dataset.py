"""Rebuild clearly synthetic policy sources and linked structured dataset."""
import hashlib
import json
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]


def main():
    documents, versions, clauses = [], [], []
    def add(code, filename, name, specs, start="2026-01-01", until=None, status="active"):
        version_id, source_id = "VER-" + code, "DOC-" + code
        versions.append(dict(id=version_id, policy_id="POL-" + code.split("-")[0],
                             effective_from=start, effective_until=until, status=status))
        lines = ["# " + name, "", "本文件为本项目编写的合成制度，仅用于学习、开发与评测，不代表任何真实企业规定。", ""]
        for spec in specs:
            lines += ["## " + spec["title"], "", spec["text"], ""]
            text_line = len(lines) - 1
            clauses.append(dict(version_id=version_id, source_id=source_id,
                                location=dict(line_start=text_line, line_end=text_line), **spec))
        raw = "\n".join(lines)
        relative = "data/policies/raw/" + filename
        (ROOT / relative).write_bytes(raw.encode("utf-8"))
        documents.append(dict(id=source_id, name=name, uri=relative, synthetic=True,
                              sha256=hashlib.sha256(raw.encode()).hexdigest()))

    def clause(id, title, text, matter, roles=(), materials=(), risks=(), exceptions=(), **extra):
        return dict(id=id, title=title, text=text, applies_to=[matter], approval_roles=list(roles),
                    approval_steps=[dict(order=n, role=r) for n,r in enumerate(roles,1)],
                    required_materials=list(materials), risks=list(risks), exceptions=list(exceptions), **extra)

    add("PROC-2026", "procurement.md", "采购管理制度（2026版）", [
        clause("CLAUSE-PROC-001", "采购金额超过十万元的审批", "单笔采购金额超过100000元的，应由部门负责人、采购负责人和财务负责人依次审批；跳过审批属于超权限采购。", "采购", ["部门负责人","采购负责人","财务负责人"], risks=["超权限采购"], amount_condition=dict(operator="gt", value="100000")),
        clause("CLAUSE-PROC-002", "采购申请材料", "采购申请应至少附采购申请单、供应商报价单和需求说明；缺少上述任一项属于材料不完整。", "采购", materials=["采购申请单","供应商报价单","需求说明"], risks=["材料不完整"]),
        clause("CLAUSE-PROC-003", "采购金额不超过十万元的审批", "单笔采购金额不超过100000元的，由部门负责人审批。", "采购", ["部门负责人"], amount_condition=dict(operator="lte", value="100000")),
    ])
    add("PROC-2025", "procurement-2025.md", "采购管理制度（2025版）", [
        clause("CLAUSE-PROC-2025-001", "采购金额超过八万元的审批", "单笔采购金额超过80000元的，应由部门负责人、采购负责人和财务负责人依次审批。", "采购", ["部门负责人","采购负责人","财务负责人"], amount_condition=dict(operator="gt",value="80000")),
    ], start="2025-01-01", until="2026-01-01", status="superseded")
    add("CONTRACT-2026", "contract.md", "合同管理制度（2026版）", [
        clause("CLAUSE-CONTRACT-001", "合同法务审核", "涉及对外权利义务的合同，应提交合同文本，在签署前必须由法务负责人进行法务审核；标准模板且未修改核心条款的合同可以适用简化审核。未经审核签约属于合规风险。", "合同签署", ["法务负责人"], ["合同文本"], ["未经审核签约"], ["标准模板且未修改核心条款"]),
    ])
    contract=clauses[-1]
    contract['exception_rules']=[dict(id=contract['id']+'#standard-template',condition='标准模板且未修改核心条款',
        all_of=['标准模板','未修改核心条款'],effect='简化审核',
        quote='标准模板且未修改核心条款的合同可以适用简化审核',retained_requirements=['法务审核'])]
    add("EXPENSE-2026", "expense.md", "费用报销制度（2026版）", [
        clause("CLAUSE-EXPENSE-001", "费用报销凭证", "费用报销应提交费用报销单、发票或合规凭证，由部门负责人审批；凭证缺失时需补正。小额公共交通支出可按规定使用行程记录，但本样例未规定小额的金额上限，需人工确认。", "费用报销", ["部门负责人"], ["费用报销单","发票或合规凭证"], ["凭证缺失"], ["小额公共交通支出可按规定使用行程记录"]),
    ])
    expense=clauses[-1]
    expense['exception_rules']=[dict(id=expense['id']+'#transport-record',condition='小额公共交通支出可按规定使用行程记录',
        all_of=['小额公共交通支出'],effect='使用行程记录',
        quote='小额公共交通支出可按规定使用行程记录，但本样例未规定小额的金额上限，需人工确认',
        manual_confirmation=True,undefined_fields=['小额的金额上限'],retained_requirements=['由部门负责人审批'])]
    add("PAYMENT-2026", "payment.md", "付款管理制度（2026版）", [
        clause("CLAUSE-PAYMENT-001", "付款前置条件", "采购付款前应提交合同文本、验收单、发票，完成合同审核、验收确认和发票校验，并由财务负责人审批；合同审核要求参见合同管理制度的合同法务审核条款。任一前置条件缺失即不满足付款条件，不得提交最终付款。", "采购付款", ["财务负责人"], ["合同文本","验收单","发票"], ["不满足付款条件"], preconditions=["合同审核","验收确认","发票校验"], dependencies=["CLAUSE-CONTRACT-001"]),
    ])
    add("SUPPLIER-2026", "supplier.md", "供应商准入制度（2026版）", [
        clause("CLAUSE-SUPPLIER-001", "供应商准入材料与审核", "供应商准入应提交营业执照、供应商准入申请表，由采购负责人、合规负责人依次审核。", "供应商准入", ["采购负责人","合规负责人"], ["营业执照","供应商准入申请表"]),
        clause("CLAUSE-SUPPLIER-002", "供应商关联风险核查", "供应商准入需由合规负责人核查关联交易风险，提交关联关系声明；关联关系声明仅向合规人员开放。", "供应商准入", ["合规负责人"], ["关联关系声明"], ["关联交易风险"], allowed_roles=["compliance"]),
    ])
    add('PROC_SCOPE-2026','procurement-scope.md','采购备案适用范围（2026版）',[
        clause('CLAUSE-PROC-SCOPE-001','总部采购备案',
            '采购备案仅适用于总部采购部的采购经办人岗位；应提交采购备案单，由采购负责人审核。其他部门或岗位不适用本条款。',
            '采购备案',['采购负责人'],['采购备案单'],
            applicable_departments=['总部采购部'],applicable_business_roles=['采购经办人'])])
    dataset = dict(documents=documents, versions=versions, clauses=clauses)
    output = ROOT / "data/policies/sample_policies.json"
    output.write_text(json.dumps(dataset, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"DATASET_BUILT documents={len(documents)} versions={len(versions)} clauses={len(clauses)}")


if __name__ == "__main__": main()
