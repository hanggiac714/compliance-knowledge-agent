"""Deterministic synthetic governance corpus; author-known, never independent gold."""
import hashlib
import json
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'src'))
from compliance_agent.contracts import PolicyDataset

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT/'data/eval/advanced-v1'


def build():
    if (OUT/'manifest.json').exists():
        raise SystemExit('already_frozen_do_not_regenerate')
    OUT.mkdir(parents=True, exist_ok=True)
    raw = ROOT/'data/policies/raw/advanced-v1'
    raw.mkdir(parents=True, exist_ok=True)
    documents, versions, clauses, fields = [], [], [], []

    def clause(identity, matter, roles, material, dependencies=(), **extra):
        text = f'【合成制度，非真实业务】{matter}须提交{material}，依次由'+ '、'.join(roles)+'审批。'
        if dependencies: text += '须先完成关联制度：'+'、'.join(dependencies)+'。'
        if extra.get('amount_condition'):
            amount = extra['amount_condition']
            phrase = {"lte":"不超过","gt":"超过"}[amount["operator"]]
            text += f"适用金额条件：{phrase}{amount['value']} 元。"
        if extra.get('applicable_departments'): text += '仅适用于'+'、'.join(extra['applicable_departments'])+'。'
        source, version = 'DOC-ADV-'+identity, 'VER-ADV-'+identity
        path = raw/(identity+'.md')
        path.write_text(text+'\n', encoding='utf-8')
        documents.append(dict(id=source,name='进阶合成制度 '+identity,uri=path.relative_to(ROOT).as_posix(),synthetic=True,
                              sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
        versions.append(dict(id=version,policy_id='POL-ADV-'+identity,effective_from='2026-01-01',status='active'))
        clauses.append(dict(id=identity,source_id=source,version_id=version,title=matter+'要求',text=text,
                            location=dict(line_start=1,line_end=1),applies_to=[matter],approval_roles=roles,
                            approval_steps=[dict(order=i+1,role=r) for i,r in enumerate(roles)],required_materials=[material],
                            dependencies=list(dependencies),**extra))
        fields.append(dict(id=identity,source_uri=path.relative_to(ROOT).as_posix(),
                           expected=[dict(kind='role',value=r) for r in roles]+[dict(kind='material',value=material)]))

    # Six-edge reverse chain plus branch; separate cycle and permission barrier.
    for i in range(7):
        clause('ADV-CHAIN-'+str(i),'资料归档'+str(i),['档案负责人'],'归档清单'+str(i),
               ['ADV-CHAIN-'+str(i-1)] if i else [])
    clause('ADV-BRANCH','项目复核',['复核负责人'],'复核表',['ADV-CHAIN-2'])
    clause('ADV-CYCLE-A','循环审核甲',['甲岗'],'甲表',['ADV-CYCLE-B'])
    clause('ADV-CYCLE-B','循环审核乙',['乙岗'],'乙表',['ADV-CYCLE-A'])
    clause('ADV-SECRET','受限审查',['合规负责人'],'受限表',allowed_roles=['compliance'])
    clause('ADV-SECRET-CHILD','公开依赖业务',['业务负责人'],'公开表',['ADV-SECRET'])
    # Same business: real candidate, complementary material, disjoint amounts/scopes.
    clause('ADV-CONFLICT-A','设备处置',['部门负责人','财务负责人'],'处置申请')
    clause('ADV-CONFLICT-B','设备处置',['财务负责人','部门负责人'],'处置清单')
    clause('ADV-COMPLEMENT-A','场地租用',['行政负责人'],'租用申请')
    clause('ADV-COMPLEMENT-B','场地租用',['行政负责人'],'场地清单')
    clause('ADV-AMOUNT-A','礼品申领',['行政负责人'],'申领单',amount_condition=dict(operator='lte',value='5000'))
    clause('ADV-AMOUNT-B','礼品申领',['财务负责人'],'审批单',amount_condition=dict(operator='gt',value='5000'))
    clause('ADV-SCOPE-A','培训报名',['研发负责人'],'研发报名表',applicable_departments=['研发部'])
    clause('ADV-SCOPE-B','培训报名',['销售负责人'],'销售报名表',applicable_departments=['销售部'])
    clause('ADV-VERSION-OLD','印章借用',['行政负责人'],'旧借用表')
    clause('ADV-VERSION-NEW','印章借用',['行政负责人','法务负责人'],'新借用表')
    versions[-2].update(policy_id='POL-ADV-SEAL',effective_until='2026-07-01',status='superseded')
    versions[-1].update(policy_id='POL-ADV-SEAL',effective_from='2026-07-01')
    dataset=PolicyDataset.model_validate(dict(documents=documents,versions=versions,clauses=clauses))
    (OUT/'dataset.json').write_text(dataset.model_dump_json(indent=2),encoding='utf-8')
    (OUT/'extraction-labels.json').write_text(json.dumps(fields,ensure_ascii=False,indent=2),encoding='utf-8')
    dev = [
        dict(id='dev-long',kind='impact',seed='ADV-CHAIN-0',max_depth=8,expected=['ADV-CHAIN-'+str(i) for i in range(1,7)]+['ADV-BRANCH'],complete=True),
        dict(id='dev-cycle',kind='impact',seed='ADV-CYCLE-A',max_depth=8,expected=['ADV-CYCLE-B'],complete=True),
        dict(id='dev-depth',kind='impact',seed='ADV-CHAIN-0',max_depth=2,expected=['ADV-CHAIN-1','ADV-CHAIN-2'],complete=False),
        dict(id='dev-hidden',kind='hidden',seed='ADV-SECRET',role='employee'),
        dict(id='dev-conflict',kind='conflict',expected_pairs=[['ADV-CONFLICT-A','ADV-CONFLICT-B']]),
        dict(id='dev-version-old',kind='visible',as_of='2026-06-30',present=['ADV-VERSION-OLD'],absent=['ADV-VERSION-NEW']),
    ]
    # Different seeds/directions, exact result caps, role/date boundary. Correlated author-known scenarios.
    holdout = [
        dict(id='hold-branch',kind='impact',seed='ADV-CHAIN-2',max_depth=8,expected=['ADV-CHAIN-'+str(i) for i in range(3,7)]+['ADV-BRANCH'],complete=True),
        dict(id='hold-cycle-reverse',kind='impact',seed='ADV-CYCLE-B',max_depth=8,expected=['ADV-CYCLE-A'],complete=True),
        dict(id='hold-result-cap',kind='impact',seed='ADV-CHAIN-0',max_depth=8,max_results=1,expected=['ADV-CHAIN-1'],complete=False),
        dict(id='hold-secret-compliance',kind='impact',seed='ADV-SECRET',role='compliance',max_depth=8,expected=['ADV-SECRET-CHILD'],complete=True),
        dict(id='hold-hidden-edge',kind='impact',seed='ADV-SECRET-CHILD',role='employee',max_depth=8,expected=[],complete=True),
        dict(id='hold-new-version',kind='visible',as_of='2026-07-01',present=['ADV-VERSION-NEW'],absent=['ADV-VERSION-OLD']),
        dict(id='hold-old-history',kind='visible',as_of='2025-12-31',present=[],absent=[c.id for c in dataset.clauses]),
        dict(id='hold-pair-budget',kind='conflict_limited',max_pairs=1),
    ]
    for name, rows in [('dev',dev),('holdout',holdout)]:
        (OUT/(name+'.jsonl')).write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in rows),encoding='utf-8')
    manifest=dict(version='advanced-v1',label_origin='developer-authored synthetic, author-known; no independent human gold',
                  holdout_policy='first execution after new source freeze; never tune on holdout',
                  scope='governance graph scenarios; separate extraction field evaluation and live QA',
                  files={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in OUT.iterdir() if p.is_file()},
                  counts=dict(documents=len(documents),clauses=len(clauses),dev=len(dev),holdout=len(holdout)),
                  limitation='Small correlated scenarios authored with the system. Holdout is an execution boundary, not blind external validation.')
    (OUT/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(manifest,ensure_ascii=True))


if __name__=='__main__': build()
