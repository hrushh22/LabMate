from __future__ import annotations

import base64
import io

from pypdf import PdfWriter

from app.services.document_extract import extract_document_text


def test_extract_text_file():
    raw = base64.b64encode(b"Bench B3 log excerpt: pump stalled at 41.2C\n").decode("ascii")

    text = extract_document_text(raw, "notes.txt")

    assert "pump stalled" in text


def test_extract_pdf_file():
    buffer = io.BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.write(buffer)
    raw = base64.b64encode(buffer.getvalue()).decode("ascii")

    # A blank page has no text -- this just proves the PDF branch runs
    # end-to-end (parses via pypdf) without raising, rather than asserting
    # specific extracted content.
    text = extract_document_text(raw, "report.pdf")

    assert text == ""


def test_extract_truncates_to_max_chars():
    raw = base64.b64encode(b"x" * 10_000).decode("ascii")

    text = extract_document_text(raw, "big.txt")

    assert len(text) == 4_000
