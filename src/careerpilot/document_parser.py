"""Safe parsing for the document types used in week two."""

from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import PurePosixPath

from pypdf import PdfReader

MAX_DOCUMENT_BYTES = 5 * 1024 * 1024
MAX_DOCUMENT_CHARS = 200_000
MAX_PDF_PAGES = 100
SUPPORTED_SUFFIXES = {".txt", ".md", ".markdown", ".pdf"}


class DocumentParseError(ValueError):
    """Raised when an uploaded document cannot be safely normalized."""


class DocumentTooLargeError(DocumentParseError):
    """A document exceeded a configured resource limit."""


@dataclass(frozen=True)
class ParsedDocument:
    content: str
    mime_type: str
    size_bytes: int
    source_name: str


def parse_document(filename: str, data: bytes, mime_type: str | None = None) -> ParsedDocument:
    """Normalize one uploaded document to UTF-8 text."""

    del mime_type  # A caller's Content-Type is not evidence of the stored content type.
    safe_name = filename.replace("\\", "/").rsplit("/", 1)[-1]
    suffix = PurePosixPath(safe_name).suffix.casefold()
    if len(safe_name) > 255 or any(ord(character) < 32 for character in safe_name):
        raise DocumentParseError("invalid document filename")
    if not safe_name or suffix not in SUPPORTED_SUFFIXES:
        supported = ", ".join(sorted(SUPPORTED_SUFFIXES))
        raise DocumentParseError(f"unsupported document type; supported suffixes: {supported}")
    if not data:
        raise DocumentParseError("uploaded document is empty")
    if len(data) > MAX_DOCUMENT_BYTES:
        raise DocumentTooLargeError(
            f"uploaded document is too large: {len(data)} bytes; limit is {MAX_DOCUMENT_BYTES}"
        )

    if suffix == ".pdf":
        try:
            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted:
                raise DocumentParseError(
                    "encrypted PDFs are not supported; upload an unencrypted copy"
                )
            if len(reader.pages) > MAX_PDF_PAGES:
                raise DocumentTooLargeError(f"PDF exceeds the {MAX_PDF_PAGES}-page limit")
            parts = []
            char_count = 0
            for page in reader.pages:
                part = page.extract_text() or ""
                char_count += len(part) + 1
                if char_count > MAX_DOCUMENT_CHARS:
                    raise DocumentTooLargeError("PDF contains too much extracted text")
                parts.append(part)
            text = "\n".join(parts)
        except DocumentParseError:
            raise
        except Exception as exc:  # pypdf exposes several parser-specific exception types.
            raise DocumentParseError("could not parse PDF; upload a valid text-based PDF") from exc
        detected_mime = "application/pdf"
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise DocumentParseError("text document must be UTF-8 encoded") from exc
        detected_mime = "text/markdown" if suffix in {".md", ".markdown"} else "text/plain"

    normalized = text.replace("\x00", "").strip()
    if not normalized:
        raise DocumentParseError("document contains no extractable text; scanned PDFs require OCR")
    if len(normalized) > MAX_DOCUMENT_CHARS:
        raise DocumentTooLargeError(f"document exceeds the {MAX_DOCUMENT_CHARS}-character limit")

    return ParsedDocument(
        content=normalized,
        mime_type=detected_mime,
        size_bytes=len(data),
        source_name=safe_name,
    )
