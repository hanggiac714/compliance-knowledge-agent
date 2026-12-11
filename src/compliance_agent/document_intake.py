"""Bounded file normalization; originals and a verified location map stay archived.

Normalized Markdown is the existing provenance boundary. PDF layout is not
inferred: pages with drawing/image content require explicit layout review.
"""
from dataclasses import dataclass, asdict
import hashlib
from io import BytesIO
import json
from pathlib import Path
import re
import zipfile
from xml.etree import ElementTree

from .contracts import PolicyVersion, SourceLocation
from .ingestion import draft_document

MAX_BYTES = 2 * 1024 * 1024
MAX_TEXT = 200000
MAX_BLOCKS = 500
PARSER_VERSION = 'bounded-normalizer-v2'
W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'


class DocumentError(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class Block:
    text: str
    page: int | None = None
    paragraph: int | None = None
    table: int | None = None
    row: int | None = None
    kind: str = 'paragraph'


def normalized_block(block):
    # PDF line wraps are layout boundaries, not reliable paragraph boundaries.
    # Preserve the extracted text in the manifest and expose one page block;
    # reviewers must still check table layout against the original.
    text=' '.join(block.text.splitlines()) if block.kind=='pdf_page_text' else block.text
    return re.sub(r'^(\s*)#',r'\1＃',text,flags=re.MULTILINE)


def parse_file(filename: str, raw: bytes):
    suffix = Path(filename).suffix.lower()
    if not raw or len(raw) > MAX_BYTES:
        raise DocumentError('empty_or_oversize_file')
    if suffix not in {'.md', '.txt', '.pdf', '.docx'}:
        raise DocumentError('unsupported_file_format')
    blocks, warnings = [], []
    if suffix in {'.md', '.txt'}:
        try:
            text = raw.decode('utf-8-sig')
        except UnicodeDecodeError:
            raise DocumentError('utf8_text_required') from None
        if '\x00' in text:
            raise DocumentError('binary_text_rejected')
        # Keep every nonempty original line. Heading-only lines become titles in
        # normalization, not discarded along with possible policy facts.
        for number, line in enumerate(text.splitlines(), 1):
            if line.strip():
                blocks.append(Block(line, paragraph=number, kind='text_line'))
    elif suffix == '.docx':
        if not raw.startswith(b'PK'):
            raise DocumentError('invalid_docx_container')
        try:
            with zipfile.ZipFile(BytesIO(raw)) as archive:
                entries = archive.infolist()
                if len(entries) > 1000 or sum(x.file_size for x in entries) > 16*1024*1024:
                    raise DocumentError('docx_expansion_limit')
                xml = archive.read('word/document.xml')
                if b'<!DOCTYPE' in xml or b'<!ENTITY' in xml:
                    raise DocumentError('docx_entities_rejected')
                tree = ElementTree.fromstring(xml)
                body = tree.find(W+'body')
                if body is None:
                    raise DocumentError('docx_body_missing')
                if tree.find('.//'+W+'drawing') is not None or tree.find('.//'+W+'pict') is not None:
                    raise DocumentError('docx_images_require_manual_review')
                paragraph = table = 0
                for element in body:
                    if element.tag == W+'p':
                        paragraph += 1
                        text = ''.join(element.itertext()) if not list(element.iter(W+'t')) else ''.join(x.text or '' for x in element.iter(W+'t'))
                        if text.strip():
                            blocks.append(Block(text, paragraph=paragraph))
                    elif element.tag == W+'tbl':
                        table += 1
                        for index, row in enumerate(element.findall(W+'tr'), 1):
                            cells = [''.join(x.text or '' for x in cell.iter(W+'t')) for cell in row.findall(W+'tc')]
                            if any(cells):
                                blocks.append(Block(' | '.join(cells), table=table, row=index, kind='table_row'))
                        warnings.append('table_cells_preserved_requires_manual_semantic_review')
                if any(e.filename.startswith('word/header') or e.filename.startswith('word/footer') for e in entries):
                    warnings.append('headers_footers_not_policy_body_manual_review')
        except (zipfile.BadZipFile, KeyError, ElementTree.ParseError, RuntimeError):
            raise DocumentError('invalid_docx_document') from None
    else:
        if not raw.startswith(b'%PDF-'):
            raise DocumentError('invalid_pdf_signature')
        from pypdf import PdfReader
        try:
            reader = PdfReader(BytesIO(raw), strict=True)
            if reader.is_encrypted:
                raise DocumentError('encrypted_pdf_requires_decryption')
            if len(reader.pages) > 100:
                raise DocumentError('pdf_page_limit')
            for index, page in enumerate(reader.pages, 1):
                text = page.extract_text() or ''
                if not text.strip():
                    raise DocumentError('pdf_scanned_or_empty_page_requires_ocr')
                # pypdf text ordering cannot certify table semantics. Surface that
                # uncertainty for every PDF instead of claiming table extraction.
                warnings.append('pdf_layout_and_tables_require_manual_review')
                blocks.append(Block(text.rstrip(),page=index,kind='pdf_page_text'))
        except DocumentError:
            raise
        except Exception:
            raise DocumentError('pdf_parse_failed') from None
    if not blocks:
        raise DocumentError('no_readable_policy_text')
    if len(blocks) > MAX_BLOCKS or sum(len(b.text) for b in blocks) > MAX_TEXT:
        raise DocumentError('extracted_content_limit')
    return blocks, sorted(set(warnings))


def store_file(root: Path, filename: str, raw: bytes, version: PolicyVersion, matter: str):
    root = Path(root).resolve()
    blocks, warnings = parse_file(filename, raw)
    digest = hashlib.sha256(raw).hexdigest()
    folder = root/'data/policies/uploads'
    folder.mkdir(parents=True, exist_ok=True)
    original = folder/(digest+Path(filename).suffix.lower())
    normalized = folder/(digest+'.v2.normalized.md')
    manifest = folder/(digest+'.v2.locations.json')
    text = '# 归一化制度原文\n来源摘要：'+digest+'\n\n'
    mapping = []
    for index, block in enumerate(blocks, 1):
        label = f'原文片段 {index}'
        if block.page: label += f' / 第{block.page}页'
        if block.table: label += f' / 表{block.table}行{block.row}'
        # Existing Markdown extractor ignores heading-only facts; wrap each
        # source line rather than letting source-controlled headings alter framing.
        body = normalized_block(block)
        text += '## '+label+'\n'+body+'\n\n'
        mapping.append(asdict(block) | {'normalized_text': body})
    normalized_raw = text.encode('utf-8')
    metadata = dict(parser_version=PARSER_VERSION, original_uri=original.relative_to(root).as_posix(),
                    original_sha256=digest, normalized_sha256=hashlib.sha256(normalized_raw).hexdigest(),
                    format=Path(filename).suffix.lower(), warnings=warnings, blocks=mapping)
    for path, content in [(original,raw),(normalized,normalized_raw),
                          (manifest,json.dumps(metadata,ensure_ascii=False,sort_keys=True).encode())]:
        if path.exists() and path.read_bytes() != content:
            raise DocumentError('immutable_intake_artifact_changed')
        if not path.exists():
            try:
                with path.open('xb') as output: output.write(content)
            except FileExistsError:
                if path.read_bytes()!=content:
                    raise DocumentError('concurrent_intake_artifact_changed') from None
    data = draft_document(root, normalized, version, matter)
    if len(data.clauses)!=len(blocks):
        raise DocumentError('normalization_block_count_mismatch')
    doc = data.documents[0].model_copy(update=dict(original_uri=metadata['original_uri'],
            original_sha256=digest, source_format=metadata['format'],
            normalization_uri=manifest.relative_to(root).as_posix(),
            normalization_sha256=hashlib.sha256(manifest.read_bytes()).hexdigest()))
    clauses = [clause.model_copy(update={'location': SourceLocation.model_validate(clause.location.model_dump() | dict(
                   page=block.page, paragraph=block.paragraph, table=block.table, row=block.row))})
               for clause,block in zip(data.clauses,blocks)]
    return data.model_copy(update={'documents':[doc],'clauses':clauses}), metadata
