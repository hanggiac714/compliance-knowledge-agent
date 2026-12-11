"""Author-known synthetic documents for career-plan development, never human gold."""
from io import BytesIO
import hashlib
import json
from pathlib import Path
import textwrap
import re
import zipfile
from xml.sax.saxutils import escape

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'data/eval/career-v1'


def word(text,table=False):
    buffer=BytesIO()
    body='<w:p><w:r><w:t>'+escape(text)+'</w:t></w:r></w:p>'
    if table:
        body+='<w:tbl><w:tr><w:tc><w:p><w:r><w:t>资料性质</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>合成演示</w:t></w:r></w:p></w:tc></w:tr></w:tbl>'
    with zipfile.ZipFile(buffer,'w',zipfile.ZIP_DEFLATED) as output:
        output.writestr('[Content_Types].xml','<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        output.writestr('_rels/.rels','<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        output.writestr('word/document.xml','<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'+body+'</w:body></w:document>')
    return buffer.getvalue()


def pdf(text,blank=False):
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    pdfmetrics.registerFont(TTFont('CareerCJK','C:/Windows/Fonts/simhei.ttf'))
    buffer=BytesIO();page=Canvas(buffer,pagesize=(595,842),invariant=1)
    if not blank:
        page.setFont('CareerCJK',12)
        lines=[];line=''
        for part in re.split(r'(?<=[。；，])',text):
            if line and len(line)+len(part)>40:
                lines.append(line);line=''
            line+=part
        if line:lines.append(line)
        for index,line in enumerate(lines):
            page.drawString(45,790-index*22,line)
    page.showPage();page.save();return buffer.getvalue()


def main():
    if (OUT/'manifest.json').exists():raise RuntimeError('corpus_exists_do_not_overwrite')
    folder=OUT/'documents';folder.mkdir(parents=True,exist_ok=True)
    labels=[]
    departments=['研发部','财务部','行政部','采购部','运营部']
    matters=['设备采购','培训报名','差旅申请','场地租用','资料借阅','样机领用']
    for index in range(30):
        identity=f'CAREER-{index+1:03d}';department=departments[index%5]
        matter=matters[index%6]+f'事项{index+1:02d}'
        amount=str((index+1)*1000);operator='gt' if index%2==0 else 'gte'
        phrase='超过' if operator=='gt' else '不低于'
        role1=department+'负责人';role2='合规负责人'
        text=(f'【合成资料，非真实企业制度】{matter}仅适用于{department}的经办专员；金额{phrase}{amount}元时，'
              f'先由{role1}、再由{role2}审批。须提交申请表和预算清单。2026-01-01生效。'
              f'采用标准模板时可简化材料核对，但仍须{role1}审批。关联前置条款为CLAUSE-PRE-{index+1:03d}。')
        suffix=['.md','.txt','.docx','.pdf'][index%4]
        path=folder/(identity+suffix)
        if suffix=='.docx':raw=word(text,table=index%3==0)
        elif suffix=='.pdf':raw=pdf(text)
        else:raw=(text+'\n').encode()
        path.write_bytes(raw)
        labels.append(dict(id=identity,source_uri=path.relative_to(ROOT).as_posix(),matter=matter,text=text,
            expected=dict(approval_roles=[role1,role2],required_materials=['申请表','预算清单'],amount_condition=dict(operator=operator,value=amount,currency='CNY'),
                          applicable_departments=[department],applicable_business_roles=['经办专员'],effective_from='2026-01-01',
                          exceptions=['采用标准模板时可简化材料核对，但仍须'+role1+'审批'],dependencies=[f'CLAUSE-PRE-{index+1:03d}']),
            split='dev' if index<20 else 'holdout'))
    # Three explicit malformed/unsupported cases, isolated from valid documents.
    invalid=OUT/'invalid';invalid.mkdir(exist_ok=True)
    (invalid/'scanned.pdf').write_bytes(pdf('',blank=True))
    (invalid/'broken.docx').write_bytes(b'PK-not-a-valid-archive')
    (invalid/'legacy.doc').write_bytes(b'unsupported-legacy-file')
    (OUT/'extraction-labels.json').write_text(json.dumps(labels[:20],ensure_ascii=False,indent=2),encoding='utf-8')
    (OUT/'catalogue-labels.json').write_text(json.dumps(labels,ensure_ascii=False,indent=2),encoding='utf-8')
    tasks={'dev':[],'holdout':[]}
    for row in labels:
        for kind,question in [('materials',row['matter']+'要准备哪些材料？'),('approval',row['matter']+'需要谁审批？'),
                              ('scope_clarification',row['matter']+'是否适用？'),('date_boundary',row['matter']+'有哪些要求？')]:
            tasks[row['split']].append(dict(id=row['id']+'-'+kind,document_id=row['id'],kind=kind,question=question,
                      role='employee',as_of='2025-12-31' if kind=='date_boundary' else '2026-11-21',
                      department=None if kind=='scope_clarification' else row['expected']['applicable_departments'][0],
                      business_role='经办专员'))
    for split,rows in tasks.items():
        (OUT/(split+'.jsonl')).write_text(''.join(json.dumps(row,ensure_ascii=False)+'\n' for row in rows),encoding='utf-8')
    manifest=dict(scope='career-v1-initial-development',label_origin='developer-authored synthetic; author-known; not independent human gold',
                  documents=30,extraction_documents=20,dev=80,holdout=40,split_unit='document/matter family; templates remain correlated',
                  status='development corpus; final thresholds/evaluator/source freeze precede first holdout execution',
                  files={p.relative_to(OUT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in OUT.rglob('*') if p.is_file()})
    (OUT/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(dict(documents=30,extraction_documents=20,dev=80,holdout=40,files=len(manifest['files'])),ensure_ascii=True))


if __name__=='__main__':main()
