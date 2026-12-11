import base64
from io import BytesIO
import json
from pathlib import Path
import zipfile
import pytest
from compliance_agent.document_intake import parse_file, store_file, DocumentError, MAX_BYTES
from compliance_agent.contracts import PolicyVersion
from compliance_agent.ingestion import IngestionQueue
from compliance_agent.provenance import validate_provenance


def docx(paragraphs, rows=()):
    from xml.sax.saxutils import escape
    content = ''.join('<w:p><w:r><w:t>'+escape(p)+'</w:t></w:r></w:p>' for p in paragraphs)
    if rows:
        content += '<w:tbl>'+''.join('<w:tr>'+''.join('<w:tc><w:p><w:r><w:t>'+escape(c)+'</w:t></w:r></w:p></w:tc>' for c in row)+'</w:tr>' for row in rows)+'</w:tbl>'
    buffer=BytesIO()
    with zipfile.ZipFile(buffer,'w') as output:
        output.writestr('word/document.xml','<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'+content+'</w:body></w:document>')
    return buffer.getvalue()


def pdf(pages):
    from reportlab.pdfgen import canvas
    output=BytesIO();drawing=canvas.Canvas(output)
    for text in pages:
        if text: drawing.drawString(50,750,text)
        drawing.showPage()
    drawing.save()
    return output.getvalue()


@pytest.mark.parametrize('name,raw,expected',[
    ('one.md','# 合成制度\n## 审批\n由财务审批。'.encode(),'由财务审批。'),
    ('two.md','## 材料\n提交申请表。'.encode(),'提交申请表。'),
    ('three.md','## 金额\n超过5000元需审批。'.encode(),'超过5000元需审批。'),
    ('one.txt','合成制度\n采购申请由财务审核。'.encode(),'采购申请由财务审核。'),
    ('two.txt','材料：申请单。'.encode(),'材料：申请单。'),
    ('three.txt','部门：研发部。'.encode(),'部门：研发部。'),
    ('one.docx',docx(['由财务负责人审核。']),'由财务负责人审核。'),
    ('two.docx',docx(['原文'],[['字段','要求'],['材料','申请单']]),'材料 | 申请单'),
    ('three.docx',docx(['适用研发部。','超过5000元。']),'超过5000元。'),
    ('one.pdf',pdf(['Synthetic policy: finance approval.']),'finance approval'),
    ('two.pdf',pdf(['Synthetic page one.','Synthetic page two.']),'page two'),
    ('three.pdf',pdf(['Required material: application form.']),'application form'),
], ids=['md-approval','md-material','md-amount','txt-approval','txt-material','txt-scope',
        'docx-paragraph','docx-table','docx-multiple','pdf-text','pdf-pages','pdf-material'])
def test_supported_formats_preserve_text_location_and_idempotency(tmp_path,name,raw,expected):
    version=PolicyVersion(id='V1',policy_id='P1',effective_from='2026-01-01',status='active')
    data,metadata=store_file(tmp_path,name,raw,version,'采购')
    assert any(expected in c.text for c in data.clauses)
    assert validate_provenance(data,tmp_path)==[]
    queue=IngestionQueue(tmp_path/'queue.sqlite3',tmp_path)
    first=queue.register(data)
    again,_=store_file(tmp_path,name,raw,version,'采购')
    assert queue.register(again)==first
    assert len(queue.list_jobs())==len(data.clauses)
    assert validate_provenance(type(data).model_validate(queue.get(first[0])['snapshot']),tmp_path)==[]
    assert all(c.location.page for c in data.clauses) if name.endswith('.pdf') else True
    if name=='two.docx':
        assert data.clauses[-1].location.table==1 and data.clauses[-1].location.row==2
        assert metadata['warnings']


@pytest.mark.parametrize('filename,raw,code',[
    ('scan.pdf',pdf(['']),'pdf_scanned_or_empty_page_requires_ocr'),
    ('broken.pdf',b'not a pdf','invalid_pdf_signature'),
    ('legacy.doc',b'unknown','unsupported_file_format'),
    ('bad.docx',b'PKbad','invalid_docx_document'),
    ('binary.txt',b'\x00','binary_text_rejected'),
    ('oversize.md',b'a'*(MAX_BYTES+1),'empty_or_oversize_file'),
], ids=['scan','signature','unsupported','broken-zip','binary','oversize'])
def test_invalid_files_are_explicit(filename,raw,code):
    with pytest.raises(DocumentError,match=code):parse_file(filename,raw)


def test_original_or_mapping_tamper_blocks_registration(tmp_path):
    version=PolicyVersion(id='V1',policy_id='P1',effective_from='2026-01-01',status='active')
    data,_=store_file(tmp_path,'policy.txt','材料：申请单。'.encode(),version,'采购')
    path=tmp_path/data.documents[0].original_uri
    path.write_bytes(b'changed')
    assert any('original_or_normalization_invalid' in e for e in validate_provenance(data,tmp_path))
    with pytest.raises(ValueError):IngestionQueue(tmp_path/'queue.sqlite3',tmp_path).register(data)


def test_api_file_upload_permissions_and_repeat(monkeypatch,tmp_path):
    from fastapi.testclient import TestClient
    from compliance_agent import admin_api
    from compliance_agent.api import app
    from compliance_agent.access import Principal
    queue=IngestionQueue(tmp_path/'q.sqlite3',tmp_path)
    monkeypatch.setattr(admin_api,'ROOT',tmp_path)
    monkeypatch.setattr(admin_api,'queue',lambda:queue)
    admin=Principal(subject='u-admin',role='admin')
    app.dependency_overrides[admin_api.reviewer]=lambda:admin
    client=TestClient(app)
    body=dict(filename='policy.txt',content_base64=base64.b64encode('由财务审批。'.encode()).decode(),
              policy_id='P1',version_id='V1',effective_from='2026-01-01',matter='采购')
    try:
        result=client.post('/admin/intake/file',json=body)
        assert result.status_code==200,result.text
        assert client.post('/admin/intake/file',json=body).json()['jobs']==result.json()['jobs']
        assert client.post('/admin/intake/file',json=body|{'content_base64':'!'}).status_code==422
        app.dependency_overrides[admin_api.reviewer]=lambda:Principal(subject='reviewer',role='compliance')
        assert client.post('/admin/intake/file',json=body).status_code==403
    finally:app.dependency_overrides.pop(admin_api.reviewer,None)
