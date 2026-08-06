"""Extracts plain text from a base64-encoded PDF or text file attachment
for the chat-with-vision endpoint's document path. Deliberately tiny and
dependency-light (pypdf, not pdfplumber -- see requirements.txt)."""

from __future__ import annotations

import base64
import io

from pypdf import PdfReader

_MAX_CHARS = 4_000


def extract_document_text(file_base64: str, file_name: str) -> str:
    raw = base64.b64decode(file_base64)
    if file_name.lower().endswith(".pdf"):
        reader = PdfReader(io.BytesIO(raw))
        text = "\n".join(page.extract_text() or "" for page in reader.pages)
    else:
        text = raw.decode("utf-8", errors="ignore")
    return text.strip()[:_MAX_CHARS]
