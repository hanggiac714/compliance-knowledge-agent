"""Development calibration probe; run inside the semantic Linux image."""
import json
from pathlib import Path
from compliance_agent.graph_store import load_default_graph
from compliance_agent.semantic import resolve_semantically
from compliance_agent.entity_linker import EntityLinker

questions=[
    ('买办公电脑找谁签字','采购'),
    ('购入一批打印机需要哪些材料','采购'),
    ('出差花的钱找公司领回需要哪些材料','费用报销'),
    ('员工垫付的交通开销如何向公司申请返还','费用报销'),
    ('协议盖章前由哪位把关','合同签署'),
    ('对外协议落笔之前谁来审查','合同签署'),
    ('给卖家结算货款前有哪些前置条件','采购付款'),
    ('货物验收后向卖方转账需要哪些材料','采购付款'),
    ('新合作方进入名单要哪些材料','供应商准入'),
    ('新供货企业成为合格合作对象需要哪些材料','供应商准入'),
    ('这个业务需要谁审批',None),
    ('材料需要哪些',None),
    ('海外并购项目适用哪条制度',None),
    ('员工落户政策是什么',None),
    ('你能讲个笑话吗',None),
    ('钱的事情谁负责',None),
]
graph=load_default_graph();graph.role='employee'
rows=[]
for question,expected in questions:
    rows.append({'question':question,'expected_matter':expected,
        'lexical_matters':[c.value for c in EntityLinker().link(question,'BusinessMatter')],
        'resolution':resolve_semantically(question,graph.active_clauses())})
report={'scope':'development calibration only, not frozen acceptance','rows':rows}
Path('/app/reports/semantic-calibration.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(report,ensure_ascii=True))
