from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
import hashlib
from pathlib import Path


@dataclass(frozen=True)
class AuditEvent:
    event_type: str
    question_sha256: str
    status: str
    intent: str
    evidence_ids: list[str]
    human_handoff: bool
    created_at: str
    role: str | None = None
    subject_sha256: str | None = None
    as_of: str | None = None
    attempts: int = 1


def make_audit_event(question: str, state, *, role=None, subject=None, as_of=None) -> AuditEvent:
    result = state.result
    return AuditEvent(
        event_type="compliance_qa",
        question_sha256=hashlib.sha256(question.encode('utf-8')).hexdigest(),
        status=result.status,
        intent=result.intent,
        evidence_ids=[x.clause_id for x in result.evidence],
        human_handoff=state.human_handoff,
        created_at=datetime.now(timezone.utc).isoformat(),
        role=role,
        subject_sha256=hashlib.sha256(subject.encode('utf-8')).hexdigest() if subject else None,
        as_of=str(as_of) if as_of else None,
        attempts=state.retries+1,
    )


def append_audit(path: str | Path, event: AuditEvent) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(asdict(event), ensure_ascii=False) + "\n")
