"""Does a generated résumé read back as what it says? The PDF and Word files this app exports are read back
as text (the same extraction the PDF importer uses) and checked for the details the résumé states: the name,
contact details, job titles, companies, years, schools and degrees. A detail the text lacks is reported, and so
is text that is spaced out or has letters with no text mapping. This is a local check: an applicant system reads
a file with its own parser, which can differ."""
import io
import re
import unicodedata

NOTE = ("A local check of the files this app exports. An applicant system reads a file with its own parser, "
        "so these results are a guide, not a prediction of any employer's system.")

_YEAR = re.compile(r"\b(?:19|20)\d{2}\b")
_GLYPH = re.compile(r"\(cid:\d+\)")
_SPACED = re.compile(r"(?<![^\W\d_])(?:[^\W\d_] ){4,}[^\W\d_](?![^\W\d_])")
_ZERO_WIDTH = re.compile("[\u200b-\u200d\u2060\ufeff]")
_PUNCTUATION = str.maketrans({
    "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2014": "-", "\u2212": "-",
    "\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"',
})


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "").translate(_PUNCTUATION)
    return re.sub(r"\s+", " ", _ZERO_WIDTH.sub("", text)).strip().casefold()


def _text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def _entries(data: dict, key: str) -> list[dict]:
    items = data.get(key) or []
    return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []


def intended_details(data: dict) -> list[tuple[str, str]]:
    """The details the résumé states, as (kind, text) pairs: what a reader should find in the file."""
    data = data if isinstance(data, dict) else {}
    header = data.get("header") if isinstance(data.get("header"), dict) else {}
    details = []
    if _text(header.get("name")):
        details.append(("Name", _text(header["name"])))
    for item in _entries(header, "contact_items"):
        if _text(item.get("text")):
            details.append(("Contact", _text(item["text"])))
    if _text(data.get("summary")):
        details.append(("Summary", _text(data["summary"]).replace("**", "")))
    for entry in _entries(data, "experience"):
        for key, kind in (("title", "Job title"), ("company", "Company")):
            if _text(entry.get(key)):
                details.append((kind, _text(entry[key])))
        for year in dict.fromkeys(_YEAR.findall(str(entry.get("date") or entry.get("dates") or ""))):
            details.append(("Year", year))
        bullets = entry.get("bullets")
        if isinstance(bullets, list):
            for bullet in bullets:
                if _text(bullet):
                    details.append(("Achievement", _text(bullet).replace("**", "")))
    for entry in _entries(data, "education"):
        for key, kind in (("school", "School"), ("degree", "Degree")):
            if _text(entry.get(key)):
                details.append((kind, _text(entry[key])))
    skills = data.get("skills")
    if isinstance(skills, dict):
        for value in skills.values():
            values = value if isinstance(value, list) else re.split(r"[,;\n]", _text(value))
            for skill in values:
                if _text(skill):
                    details.append(("Skill", _text(skill)))
    return details


def _missing(details: list[tuple[str, str]], text: str) -> list[dict]:
    haystack = _fold(text)
    return [{"kind": kind, "text": value} for kind, value in details if _fold(value) not in haystack]


def _warnings(text: str) -> list[str]:
    if not _fold(text):
        return ["no_text"]
    warnings = []
    if _GLYPH.search(text):
        warnings.append("glyphs")
    if _SPACED.search(text):
        warnings.append("spaced")
    return warnings


def check_pdf(details: list[tuple[str, str]], text: str) -> dict:
    missing = _missing(details, text)
    return {"found": len(details) - len(missing), "total": len(details), "missing": missing,
            "warnings": _warnings(text), "header_only": []}


def check_docx(details: list[tuple[str, str]], body: str, headers: str) -> dict:
    missing = _missing(details, body)
    header_only = [item["text"] for item in missing if _fold(item["text"]) in _fold(headers)]
    warnings = _warnings(body)
    if header_only:
        warnings.append("header_only")
    return {"found": len(details) - len(missing), "total": len(details), "missing": missing,
            "warnings": warnings, "header_only": header_only}


def pdf_text(pdf_bytes: bytes) -> str:
    import pdfplumber

    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        return "\n".join(page.extract_text() or "" for page in pdf.pages)


def docx_parts(docx_bytes: bytes) -> tuple[str, str]:
    """(body text, header and footer text) of a Word file. Tables count as body text."""
    import docx

    document = docx.Document(io.BytesIO(docx_bytes))
    body = [paragraph.text for paragraph in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            body.extend(cell.text for cell in row.cells)
    headers = []
    for section in document.sections:
        for part in (section.header, section.footer):
            headers.extend(paragraph.text for paragraph in part.paragraphs)
    return "\n".join(body), "\n".join(headers)
