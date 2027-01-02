import re
from pathlib import Path

from docx import Document as DocxDocument
from docx.document import Document as DocxDocumentType
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph
from pypdf import PdfReader
from pypdf.errors import PdfReadError

from app.ingestion.schemas import ExtractedSegment, ExtractionError

_MD_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".md"}


def _clean_heading(text: str) -> str | None:
    cleaned = re.sub(r"\s+", " ", text).strip()
    return cleaned[:255] if cleaned else None


def extract_pdf(file_path: Path) -> list[ExtractedSegment]:
    """Extract text page-by-page from a PDF, preserving real 1-indexed page numbers."""
    try:
        reader = PdfReader(str(file_path))
    except (PdfReadError, OSError, ValueError) as exc:
        raise ExtractionError("Failed to read PDF file (corrupted or invalid structure)") from exc

    if reader.is_encrypted:
        raise ExtractionError("Encrypted PDF files are not supported")

    segments: list[ExtractedSegment] = []
    current_section: str | None = None

    for page_idx, page in enumerate(reader.pages, start=1):
        try:
            raw_text = page.extract_text() or ""
        except Exception as exc:
            raise ExtractionError(f"Failed to extract text from PDF page {page_idx}") from exc

        stripped = raw_text.strip()
        if not stripped:
            continue

        # Best-effort section title capture from obvious short title lines without inventing sections.
        first_line = stripped.splitlines()[0].strip()
        if first_line and len(first_line) <= 100 and not first_line.endswith("."):
            if first_line.isupper() or re.match(r"^\d+(\.\d+)*\s+\S", first_line):
                current_section = _clean_heading(first_line)

        segments.append(
            ExtractedSegment(
                text=stripped,
                page_number=page_idx,
                section_title=current_section,
                source_type="pdf",
            )
        )

    if not segments:
        raise ExtractionError("PDF file contains no extractable text")

    return segments


def _iter_docx_blocks(doc: DocxDocumentType):
    """Yield Paragraph and Table objects in true document body order."""
    body = doc.element.body
    for child in body.iterchildren():
        if isinstance(child, CT_P):
            yield Paragraph(child, doc)
        elif isinstance(child, CT_Tbl):
            yield Table(child, doc)


def extract_docx(file_path: Path) -> list[ExtractedSegment]:
    """Extract headings, paragraphs, and table text from a DOCX file.

    DOCX is a flow layout format without fixed pagination, so page_number is always None.
    """
    try:
        doc = DocxDocument(str(file_path))
    except Exception as exc:
        raise ExtractionError("Failed to read DOCX file (corrupted or invalid archive)") from exc

    segments: list[ExtractedSegment] = []
    current_section: str | None = None
    buffer: list[str] = []

    def flush_buffer() -> None:
        if not buffer:
            return
        combined = "\n".join(buffer).strip()
        buffer.clear()
        if combined:
            segments.append(
                ExtractedSegment(
                    text=combined,
                    page_number=None,  # Never invent DOCX page numbers.
                    section_title=current_section,
                    source_type="docx",
                )
            )

    for block in _iter_docx_blocks(doc):
        if isinstance(block, Paragraph):
            text = block.text.strip()
            if not text:
                continue
            style_name = (block.style.name if block.style and block.style.name else "").lower()
            if style_name.startswith("heading") or style_name == "title":
                flush_buffer()
                current_section = _clean_heading(text)
                buffer.append(text)
            else:
                buffer.append(text)
        else:
            # Render table rows as pipe-delimited text so policy numbers in tables stay readable.
            for row in block.rows:
                cells = [cell.text.strip().replace("\n", " ") for cell in row.cells]
                if any(cells):
                    buffer.append(" | ".join(cells))

    flush_buffer()

    if not segments:
        raise ExtractionError("DOCX file contains no extractable text")

    return segments


def extract_markdown(file_path: Path) -> list[ExtractedSegment]:
    """Extract Markdown sections using heading markers; page_number is always None."""
    try:
        raw_bytes = file_path.read_bytes()
    except OSError as exc:
        raise ExtractionError("Failed to read Markdown file") from exc

    if b"\x00" in raw_bytes:
        raise ExtractionError("Markdown file contains invalid binary null bytes")

    try:
        raw_text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ExtractionError("Markdown file must be valid UTF-8 text") from exc

    if not raw_text.strip():
        raise ExtractionError("Markdown file is empty")

    segments: list[ExtractedSegment] = []
    current_section: str | None = None
    buffer: list[str] = []

    def flush_buffer() -> None:
        if not buffer:
            return
        combined = "\n".join(buffer).strip()
        buffer.clear()
        if combined:
            segments.append(
                ExtractedSegment(
                    text=combined,
                    page_number=None,
                    section_title=current_section,
                    source_type="md",
                )
            )

    for line in raw_text.replace("\r\n", "\n").replace("\r", "\n").splitlines():
        match = _MD_HEADING_RE.match(line)
        if match:
            flush_buffer()
            current_section = _clean_heading(match.group(2))
            buffer.append(line.strip())
        else:
            buffer.append(line)

    flush_buffer()

    if not segments:
        raise ExtractionError("Markdown file contains no extractable text")

    return segments


def extract_file(file_path: Path, extension: str | None = None) -> list[ExtractedSegment]:
    """Dispatch extraction by file extension (.pdf, .docx, .md)."""
    if not file_path.is_file():
        raise ExtractionError("Policy file could not be found in storage")

    ext = (extension if extension is not None else file_path.suffix).lower()
    if ext not in _SUPPORTED_EXTENSIONS:
        raise ExtractionError(f"Unsupported file format: {ext or 'unknown'}")

    if ext == ".pdf":
        return extract_pdf(file_path)
    if ext == ".docx":
        return extract_docx(file_path)
    return extract_markdown(file_path)
