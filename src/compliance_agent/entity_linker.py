from __future__ import annotations
from dataclasses import dataclass
import json
from pathlib import Path
import re
from .contracts import AmountCondition


@dataclass(frozen=True)
class EntityCandidate:
    entity_type: str
    value: str
    score: float
    matched_text: str


class EntityLinker:
    """Typed, curated alias resolution. This is lexical linking, not embeddings."""
    def __init__(self, aliases=None, clauses=()):
        catalog = Path(__file__).resolve().parents[2]/'data/entities/catalog.json'
        self.catalog=json.loads(catalog.read_text(encoding='utf-8'))
        if aliases:
            self.catalog={kind:{value:[value] for value in values} for kind,values in aliases.items()}
        for clause in clauses:
            for kind,values in [('BusinessMatter',clause.applies_to),('Role',clause.approval_roles),
                                ('Material',clause.required_materials),('Risk',clause.risks),
                                ('Department',clause.applicable_departments),('BusinessRole',clause.applicable_business_roles)]:
                entries=self.catalog.setdefault(kind,{})
                for value in values:
                    entries.setdefault(value,[value])

    def mentions(self,text,entity_type=None):
        found=[]
        for kind,entries in self.catalog.items():
            if entity_type and entity_type!=kind:continue
            spans=[]
            for canonical,aliases in entries.items():
                for alias in aliases:
                    for match in re.finditer(re.escape(alias),text):
                        spans.append((match.start(),match.end(),canonical,alias))
            # Suppress a shorter match embedded in an explicit longer phrase of the same type.
            for start,end,canonical,alias in spans:
                if any(a<=start and b>=end and b-a>end-start for a,b,_,_ in spans):continue
                found.append((start,EntityCandidate(kind,canonical,1.0 if alias==canonical else .95,alias)))
        return sorted(found,key=lambda x:(x[0],x[1].entity_type,-len(x[1].matched_text)))

    def link(self,text,entity_type=None):
        values={}
        for _,candidate in self.mentions(text,entity_type):
            key=(candidate.entity_type,candidate.value)
            if key not in values or candidate.score>values[key].score:values[key]=candidate
        return list(values.values())

    def resolve_matter(self,text):
        candidates=self.link(text,'BusinessMatter')
        return (candidates[0].value if len(candidates)==1 else None), candidates, len(candidates)!=1

    @staticmethod
    def amount(text: str) -> AmountCondition | None:
        match = re.search(r"(大于等于|小于等于|不超过|不低于|超过|大于|高于|低于|小于|至少|至多|等于)?\s*([\d,]+(?:\.\d+)?)\s*(万元|万|元)", text)
        if not match:
            chinese=re.search(r'(大于等于|小于等于|不超过|不低于|超过|大于|高于|低于|小于|至少|至多|等于)?\s*([零〇一二两三四五六七八九十百千万]+)\s*元',text)
            if not chinese:return None
            digits={c:i for i,c in enumerate('零一二三四五六七八九')}
            digits.update({'〇':0,'两':2})
            total=section=number=0
            expression=chinese.group(2)
            if all(c in digits for c in expression):
                total=int(''.join(str(digits[c]) for c in expression))
            else:
                for char in expression:
                    if char in digits:number=digits[char]
                    elif char=='万':
                        total+=(section+number or 1)*10000
                        section=number=0
                    else:
                        section+=(number or 1)*{'十':10,'百':100,'千':1000}[char]
                        number=0
                total+=section+number
            normalized=text[:chinese.start()]+(chinese.group(1) or '')+str(total)+'元'+text[chinese.end():]
            return EntityLinker.amount(normalized)
        if match.start(2)>0 and text[match.start(2)-1]=='-':
            raise ValueError('negative_business_amount')
        from decimal import Decimal
        value = Decimal(match.group(2).replace(",", ""))
        if "万" in match.group(3):
            value *= 10000
        operator = {"大于等于":"gte", "小于等于":"lte", "不超过":"lte", "不低于":"gte", "超过":"gt", "大于":"gt", "高于":"gt",
                    "低于":"lt", "小于":"lt", "至少":"gte", "至多":"lte"}.get(match.group(1), "eq")
        return AmountCondition(operator=operator, value=value)
