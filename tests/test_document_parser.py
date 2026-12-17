import io

import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from careerpilot.document_parser import (
    MAX_DOCUMENT_BYTES,
    MAX_DOCUMENT_CHARS,
    MAX_PDF_PAGES,
    DocumentParseError,
    DocumentTooLargeError,
    parse_document,
)


def pdf_bytes(
    *, text: str | None = "Python developer", pages: int = 1, encrypted: bool = False
) -> bytes:
    writer = PdfWriter()
    for _ in range(pages):
        page = writer.add_blank_page(width=200, height=200)
        if text:
            font = DictionaryObject(
                {
                    NameObject("/Type"): NameObject("/Font"),
                    NameObject("/Subtype"): NameObject("/Type1"),
                    NameObject("/BaseFont"): NameObject("/Helvetica"),
                }
            )
            page[NameObject("/Resources")] = DictionaryObject(
                {
                    NameObject("/Font"): DictionaryObject(
                        {NameObject("/F1"): writer._add_object(font)}
                    )
                }
            )
            stream = DecodedStreamObject()
            stream.set_data(f"BT /F1 12 Tf 10 100 Td ({text}) Tj ET".encode("ascii"))
            page[NameObject("/Contents")] = writer._add_object(stream)
    if encrypted:
        writer.encrypt("test-only-password")
    target = io.BytesIO()
    writer.write(target)
    return target.getvalue()


def test_text_pdf_extracts_real_text_and_normalizes_metadata() -> None:
    parsed = parse_document("../../job.pdf", pdf_bytes(), "application/javascript")
    assert "Python developer" in parsed.content
    assert parsed.source_name == "job.pdf"
    assert parsed.mime_type == "application/pdf"


@pytest.mark.parametrize("suffix", [".txt", ".md", ".markdown"])
def test_utf8_bom_and_windows_filename(suffix: str) -> None:
    parsed = parse_document("C:\\fakepath\\岗位" + suffix, "熟悉 Python".encode("utf-8-sig"))
    assert parsed.content == "熟悉 Python"
    assert parsed.source_name == "岗位" + suffix


@pytest.mark.parametrize("data", [b"", b"   ", b"\xff\xfe", b"\x00\x00"])
def test_invalid_text_is_rejected(data: bytes) -> None:
    with pytest.raises(DocumentParseError):
        parse_document("job.txt", data)


@pytest.mark.parametrize("filename,data", [("job.exe", b"Python"), ("job.pdf", b"not a PDF")])
def test_invalid_file_types_and_broken_pdf(filename: str, data: bytes) -> None:
    with pytest.raises(DocumentParseError):
        parse_document(filename, data)


def test_encrypted_and_image_only_pdfs_are_explained() -> None:
    with pytest.raises(DocumentParseError, match="encrypted"):
        parse_document("job.pdf", pdf_bytes(encrypted=True))
    with pytest.raises(DocumentParseError, match="OCR"):
        parse_document("job.pdf", pdf_bytes(text=None))


def test_parser_resource_limits() -> None:
    with pytest.raises(DocumentTooLargeError):
        parse_document("job.txt", b"x" * (MAX_DOCUMENT_BYTES + 1))
    with pytest.raises(DocumentTooLargeError):
        parse_document("job.txt", b"x" * (MAX_DOCUMENT_CHARS + 1))
    with pytest.raises(DocumentTooLargeError):
        parse_document("job.pdf", pdf_bytes(pages=MAX_PDF_PAGES + 1, text=None))
