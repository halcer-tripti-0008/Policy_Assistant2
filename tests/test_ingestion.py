from pathlib import Path

import pytest
from docx import Document as DocxDocument

from app.ingestion.chunker import chunk_segments, normalize_text
from app.ingestion.extractors import extract_docx, extract_file, extract_markdown, extract_pdf
from app.ingestion.schemas import ExtractedSegment, ExtractionError


def _build_two_page_pdf(path: Path, page1_text: str, page2_text: str) -> None:
    """Create a valid minimal 2-page PDF containing real extractable text objects."""
    def _escape(text: str) -> str:
        return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    s1 = f"BT /F1 12 Tf 72 720 Td ({_escape(page1_text)}) Tj ET".encode("latin-1")
    s2 = f"BT /F1 12 Tf 72 720 Td ({_escape(page2_text)}) Tj ET".encode("latin-1")

    objects: list[bytes] = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 5 0 R >> >> /Contents 6 0 R >> endobj\n",
        b"4 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 5 0 R >> >> /Contents 7 0 R >> endobj\n",
        b"5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
        f"6 0 obj << /Length {len(s1)} >> stream\n".encode("ascii") + s1 + b"\nendstream endobj\n",
        f"7 0 obj << /Length {len(s2)} >> stream\n".encode("ascii") + s2 + b"\nendstream endobj\n",
    ]

    buf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(len(buf))
        buf.extend(obj)

    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    buf.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        buf.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    buf.extend(
        f"trailer << /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "ascii"
        )
    )
    path.write_bytes(bytes(buf))


def test_extract_pdf_preserves_real_page_numbers(tmp_path: Path) -> None:
    pdf_path = tmp_path / "sample.pdf"
    _build_two_page_pdf(
        pdf_path,
        "LEAVE POLICY\nAnnual leave entitlement is 22 days.",
        "TRAVEL POLICY\nDaily meal allowance is $65.",
    )

    segments = extract_pdf(pdf_path)
    assert len(segments) == 2
    assert segments[0].page_number == 1
    assert "22 days" in segments[0].text
    assert segments[1].page_number == 2
    assert "$65" in segments[1].text


def test_extract_docx_preserves_headings_and_never_invents_pages(tmp_path: Path) -> None:
    docx_path = tmp_path / "policy.docx"
    doc = DocxDocument()
    doc.add_heading("Remote Work Policy", level=1)
    doc.add_paragraph("Employees may work remotely up to 2 days per week.")
    doc.add_heading("Stipend", level=2)
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Item"
    table.cell(0, 1).text = "Amount"
    table.cell(1, 0).text = "Home Office"
    table.cell(1, 1).text = "$500"
    doc.save(str(docx_path))

    segments = extract_docx(docx_path)
    assert len(segments) == 2
    assert segments[0].section_title == "Remote Work Policy"
    assert segments[0].page_number is None
    assert "2 days per week" in segments[0].text
    assert segments[1].section_title == "Stipend"
    assert segments[1].page_number is None
    assert "$500" in segments[1].text


def test_extract_markdown_preserves_sections_and_no_page_number(tmp_path: Path) -> None:
    md_path = tmp_path / "policy.md"
    md_path.write_text(
        "# Password Policy\n\nPasswords must be 12+ characters.\n\n## MFA\n\nMFA is mandatory.\n",
        encoding="utf-8",
    )

    segments = extract_markdown(md_path)
    assert len(segments) == 2
    assert segments[0].section_title == "Password Policy"
    assert segments[0].page_number is None
    assert segments[1].section_title == "MFA"
    assert segments[1].page_number is None


def test_extract_handles_empty_corrupted_and_unsupported(tmp_path: Path) -> None:
    bad_pdf = tmp_path / "broken.pdf"
    bad_pdf.write_bytes(b"not a real pdf")
    with pytest.raises(ExtractionError):
        extract_pdf(bad_pdf)

    bad_docx = tmp_path / "broken.docx"
    bad_docx.write_bytes(b"not a real zip")
    with pytest.raises(ExtractionError):
        extract_docx(bad_docx)

    empty_md = tmp_path / "empty.md"
    empty_md.write_text("   \n\n  ", encoding="utf-8")
    with pytest.raises(ExtractionError):
        extract_markdown(empty_md)

    unsupported = tmp_path / "notes.exe"
    unsupported.write_bytes(b"MZ")
    with pytest.raises(ExtractionError):
        extract_file(unsupported)


def test_normalize_and_overlapping_chunk_metadata() -> None:
    raw = "Line 1   with   spaces\r\n\r\n\r\n\r\n" + ("word " * 120)
    normalized = normalize_text(raw)
    assert "\r" not in normalized
    assert "   " not in normalized

    segments = [
        ExtractedSegment(
            text=normalized,
            page_number=3,
            section_title="Benefits",
            source_type="pdf",
        )
    ]
    chunks = chunk_segments(segments, chunk_size_chars=250, chunk_overlap_chars=50)
    assert len(chunks) >= 2
    assert chunks[0].chunk_index == 0
    assert chunks[1].chunk_index == 1
    assert chunks[0].page_number == 3
    assert chunks[0].section_title == "Benefits"
    assert chunks[0].token_count > 0
    assert chunks[0].metadata_json["source_type"] == "pdf"
    assert chunks[0].metadata_json["page_number"] == 3
