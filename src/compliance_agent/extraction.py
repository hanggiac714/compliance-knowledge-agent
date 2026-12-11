from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ExtractedClause:
    """保留原文定位的最小条款抽取结果。"""

    clause_id: str
    title: str
    text: str
    source_path: str
    heading_line: int
    text_line: int
    text_line_end: int


def extract_markdown_clauses(path: str | Path, prefix: str) -> list[ExtractedClause]:
    path = Path(path)
    lines = path.read_text(encoding="utf-8").splitlines()
    results: list[ExtractedClause] = []
    current_title: str | None = None
    current_heading_line = 0
    paragraphs: list[str] = []
    first_text_line = 0
    last_text_line = 0

    def flush() -> None:
        if current_title and paragraphs:
            results.append(ExtractedClause(
                clause_id=f"{prefix}-{len(results) + 1:03d}",
                title=current_title, text="\n".join(lines[first_text_line - 1:last_text_line]),
                source_path=str(path), heading_line=current_heading_line,
                text_line=first_text_line,
                text_line_end=last_text_line,
            ))

    for line_no, raw in enumerate(lines, 1):
        line = raw.strip()
        if line.startswith("## "):
            flush()
            paragraphs = []
            first_text_line = 0
            current_title = line[3:].strip()
            current_heading_line = line_no
            continue
        if current_title and line and not line.startswith("#"):
            if not first_text_line:
                first_text_line = line_no
            paragraphs.append(re.sub(r"\s+", " ", line))
            last_text_line = line_no
    flush()
    return results


def extract_directory(directory: str | Path) -> list[ExtractedClause]:
    directory = Path(directory)
    clauses: list[ExtractedClause] = []
    for index, path in enumerate(sorted(directory.glob("*.md")), 1):
        clauses.extend(extract_markdown_clauses(path, f"EXTRACT-{index:02d}"))
    return clauses
