from compliance_agent.quality import extraction_quality
from compliance_agent.extraction_review import review_extraction


def test_valid_citation_is_not_semantic_field_correctness():
    text='申请人提交申请表；财务负责人审批。'
    record=review_extraction(text,{'facts':[{'kind':'role','value':'申请人','quote':text}]})
    result=extraction_quality(text,[{'kind':'role','value':'财务负责人'}],record)
    assert result['quote_valid']==1
    assert result['fields']['role']['false_positive']==1
    assert result['fields']['role']['false_negative']==1
    assert result['human_approval']=='not_performed'


def test_duplicate_facts_do_not_inflate_recall():
    text='财务负责人审批。'
    fact={'kind':'role','value':'财务负责人','quote':text}
    result=extraction_quality(text,[{'kind':'role','value':'财务负责人'}],review_extraction(text,{'facts':[fact,fact]}))
    assert result['fields']['role']['true_positive']==1
