import base64
import hashlib
import hmac
import html
import io
import json
import logging
import mimetypes
import os
import re
import requests
import zlib
import zipfile
from collections import Counter
from datetime import timedelta
from typing import Iterable
from xml.etree import ElementTree as ET

from django.conf import settings
from django.core.files.base import ContentFile
from django.db.models import Count, Q, Sum
from django.utils import timezone

from .models import FileActivity, FileVersion, UploadedFile

try:
    from cryptography.fernet import Fernet
except Exception:  # pragma: no cover
    Fernet = None

try:
    from PIL import Image
except ImportError:  # pragma: no cover
    Image = None

try:
    from PyPDF2 import PdfReader, PdfWriter
except ImportError:  # pragma: no cover
    PdfReader = None
    PdfWriter = None

try:
    from docx import Document
except ImportError:  # pragma: no cover
    Document = None

try:
    import faiss  # type: ignore
except ImportError:  # pragma: no cover
    faiss = None

try:
    from sentence_transformers import SentenceTransformer
except ImportError:  # pragma: no cover
    SentenceTransformer = None


STOP_WORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "has", "in",
    "is", "it", "of", "on", "or", "that", "the", "to", "was", "were", "with",
    "my", "me", "show", "recent", "latest", "files", "file",
}

RTF_DESTINATIONS = {
    "fonttbl", "colortbl", "stylesheet", "info", "pict", "object", "fldinst",
    "header", "footer", "headerl", "headerr", "footerl", "footerr", "annotation",
    "latentstyles", "listtable", "listoverridetable", "generator", "themedata",
    "datastore", "xmlnstbl", "rsidtbl", "mathpr", "colorschememapping",
}

SENSITIVE_PATTERNS = {
    "emails": r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b",
    "phones": r"\b(?:\+?\d{1,3}[-.\s]?)?(?:\(?\d{3}\)?[-.\s]?)\d{3}[-.\s]?\d{4}\b",
    "password_like": r"(?i)\b(?:password|passwd|pwd|secret|token|api[_-]?key)\b",
}

_EMBEDDING_MODEL = None
OPENAI_TIMEOUT_SECONDS = 45
logger = logging.getLogger(__name__)


def get_fernet():
    if not Fernet:
        return None
    digest = hashlib.sha256(settings.SECRET_KEY.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def _fallback_encrypt(raw_bytes: bytes) -> bytes:
    key = hashlib.sha256(settings.SECRET_KEY.encode("utf-8")).digest()
    stream = bytes(raw_bytes[index] ^ key[index % len(key)] for index in range(len(raw_bytes)))
    signature = hmac.new(key, stream, hashlib.sha256).hexdigest().encode("ascii")
    return b"fallback:" + signature + b":" + base64.urlsafe_b64encode(stream)


def _fallback_decrypt(raw_bytes: bytes) -> bytes:
    prefix = b"fallback:"
    if not raw_bytes.startswith(prefix):
        raise ValueError("Unsupported fallback payload.")
    payload = raw_bytes[len(prefix):]
    signature, encoded = payload.split(b":", 1)
    key = hashlib.sha256(settings.SECRET_KEY.encode("utf-8")).digest()
    stream = base64.urlsafe_b64decode(encoded)
    expected = hmac.new(key, stream, hashlib.sha256).hexdigest().encode("ascii")
    if not hmac.compare_digest(signature, expected):
        raise ValueError("Encrypted file integrity check failed.")
    return bytes(stream[index] ^ key[index % len(key)] for index in range(len(stream)))


def encrypt_bytes(raw_bytes: bytes) -> bytes:
    fernet = get_fernet()
    if fernet:
        return fernet.encrypt(raw_bytes)
    return _fallback_encrypt(raw_bytes)


def decrypt_bytes(raw_bytes: bytes) -> bytes:
    fernet = get_fernet()
    if raw_bytes.startswith(b"fallback:"):
        return _fallback_decrypt(raw_bytes)
    if fernet:
        try:
            return fernet.decrypt(raw_bytes)
        except Exception:
            pass
    # Backward compatibility for files saved before encryption fallback logic
    # or files created while the app ran without crypto support.
    return raw_bytes


def encrypt_text(value: str) -> str:
    if not value:
        return ""
    return encrypt_bytes(value.encode("utf-8")).decode("utf-8")


def decrypt_text(value: str) -> str:
    if not value:
        return ""
    return decrypt_bytes(value.encode("utf-8")).decode("utf-8", errors="ignore")


def normalise_filename(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("_") or "file"


def guess_mime_and_extension(filename: str):
    mime_type, _ = mimetypes.guess_type(filename)
    extension = os.path.splitext(filename)[1].lower()
    return mime_type or "application/octet-stream", extension


def compute_hash(raw_bytes: bytes) -> str:
    return hashlib.sha256(raw_bytes).hexdigest()


def create_binary_preview(raw_bytes: bytes, limit: int = 256) -> str:
    return " ".join(f"{byte:08b}" for byte in raw_bytes[:limit])


def _extract_pdf_text_basic(raw_bytes: bytes) -> str:
    snippets = []
    for match in re.findall(rb"\(([^()]*)\)\s*Tj", raw_bytes):
        try:
            text = match.decode("latin-1", errors="ignore")
        except Exception:
            continue
        text = text.replace("\\n", " ").replace("\\r", " ").replace("\\t", " ")
        text = text.replace("\\(", "(").replace("\\)", ")").replace("\\\\", "\\")
        if any(character.isalpha() for character in text):
            snippets.append(text)
    return " ".join(snippets)


def _extract_docx_text_basic(raw_bytes: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as archive:
            document_xml = archive.read("word/document.xml")
    except Exception:
        return ""

    try:
        root = ET.fromstring(document_xml)
    except Exception:
        return ""

    paragraphs = []
    namespace = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    for paragraph in root.findall(".//w:p", namespace):
        chunks = [node.text for node in paragraph.findall(".//w:t", namespace) if node.text]
        if chunks:
            paragraphs.append("".join(chunks))
    return "\n".join(paragraphs)


def _extract_xlsx_text_basic(raw_bytes: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as archive:
            shared_strings = []
            if "xl/sharedStrings.xml" in archive.namelist():
                shared_root = ET.fromstring(archive.read("xl/sharedStrings.xml"))
                namespace = {"a": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
                for item in shared_root.findall(".//a:si", namespace):
                    text = "".join(node.text or "" for node in item.findall(".//a:t", namespace))
                    shared_strings.append(text)

            sheet_text = []
            namespace = {"a": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
            for name in archive.namelist():
                if not name.startswith("xl/worksheets/") or not name.endswith(".xml"):
                    continue
                root = ET.fromstring(archive.read(name))
                for cell in root.findall(".//a:c", namespace):
                    value = cell.find("a:v", namespace)
                    if value is None or value.text is None:
                        continue
                    if cell.attrib.get("t") == "s":
                        try:
                            sheet_text.append(shared_strings[int(value.text)])
                        except Exception:
                            sheet_text.append(value.text)
                    else:
                        sheet_text.append(value.text)
            return "\n".join(sheet_text)
    except Exception:
        return ""


def _strip_rtf_ignorable_groups(text: str) -> str:
    result: list[str] = []
    index = 0
    length = len(text)

    while index < length:
        if text[index] != "{":
            result.append(text[index])
            index += 1
            continue

        cursor = index + 1
        while cursor < length and text[cursor].isspace():
            cursor += 1
        if cursor < length and text[cursor:cursor + 2] == r"\*":
            cursor += 2
            while cursor < length and text[cursor].isspace():
                cursor += 1
        destination_match = re.match(r"\\([a-zA-Z]+)", text[cursor:])
        if destination_match and destination_match.group(1).lower() in RTF_DESTINATIONS:
            depth = 1
            cursor += len(destination_match.group(0))
            while cursor < length and depth:
                if text[cursor] == "{":
                    depth += 1
                elif text[cursor] == "}":
                    depth -= 1
                cursor += 1
            index = cursor
            continue

        result.append(text[index])
        index += 1

    return "".join(result)


def _extract_rtf_text(raw_bytes: bytes) -> str:
    text = raw_bytes.decode("latin-1", errors="ignore")
    text = _strip_rtf_ignorable_groups(text)
    output: list[str] = []
    group_stack = []
    skip_depth = 0
    index = 0

    while index < len(text):
        char = text[index]

        if char == "{":
            group_stack.append(skip_depth)
            index += 1
            continue

        if char == "}":
            if group_stack:
                skip_depth = group_stack.pop()
            index += 1
            continue

        if char == "\\":
            if text[index:index + 2] in {"\\{", "\\}", "\\\\"}:
                if skip_depth == 0:
                    output.append(text[index + 1])
                index += 2
                continue

            if text[index:index + 2] == "\\*":
                match = re.match(r"\\\*\\([a-zA-Z]+)", text[index:])
                if match and match.group(1).lower() in RTF_DESTINATIONS:
                    skip_depth = len(group_stack) + 1
                index += 2
                continue

            hex_match = re.match(r"\\'([0-9a-fA-F]{2})", text[index:])
            if hex_match:
                if skip_depth == 0:
                    try:
                        output.append(bytes.fromhex(hex_match.group(1)).decode("cp1252"))
                    except Exception:
                        pass
                index += len(hex_match.group(0))
                continue

            unicode_match = re.match(r"\\u(-?\d+)\??", text[index:])
            if unicode_match:
                if skip_depth == 0:
                    value = int(unicode_match.group(1))
                    if value < 0:
                        value += 65536
                    output.append(chr(value))
                index += len(unicode_match.group(0))
                continue

            control_match = re.match(r"\\([a-zA-Z]+)(-?\d*) ?", text[index:])
            if control_match:
                control = control_match.group(1).lower()
                if skip_depth == 0:
                    if control in {"par", "line"}:
                        output.append("\n")
                    elif control in {"tab"}:
                        output.append("\t")
                    elif control in {"emdash"}:
                        output.append("-")
                    elif control in {"endash"}:
                        output.append("-")
                    elif control in {"lquote", "rquote"}:
                        output.append("'")
                    elif control in {"ldblquote", "rdblquote"}:
                        output.append('"')
                if control in RTF_DESTINATIONS:
                    skip_depth = len(group_stack) + 1
                index += len(control_match.group(0))
                continue

        if skip_depth == 0:
            output.append(char)
        index += 1

    cleaned = clean_extracted_text("".join(output))
    if len(cleaned) > 2000:
        paragraphs = [part.strip() for part in re.split(r"\n+", cleaned) if part.strip()]
        meaningful = [
            part for part in paragraphs
            if len(re.findall(r"\b[a-zA-Z]{3,}\b", part)) >= 4
            and not re.fullmatch(r"(?:[A-Za-z0-9 ()/_-]+;){4,}", part)
        ]
        if meaningful:
            cleaned = "\n".join(meaningful)
    return cleaned


def clean_extracted_text(text: str) -> str:
    value = html.unescape(text or "")
    value = "".join(
        character
        for character in value
        if character not in {"\x00"}
        and not (0xD800 <= ord(character) <= 0xDFFF)
    )
    value = value.encode("utf-8", errors="ignore").decode("utf-8", errors="ignore")
    value = value.replace("\r", "\n")
    value = re.sub(r"[ \t\f\v]+", " ", value)
    value = re.sub(r"\n{3,}", "\n\n", value)
    value = re.sub(r"[^\S\n]+", " ", value)
    value = re.sub(r"(\\[a-zA-Z]+-?\d* ?){3,}", " ", value)
    value = re.sub(r"[{}]+", " ", value)
    value = re.sub(r"(?:\*\w+;?){4,}", " ", value)
    return value.strip()


def extract_text_from_file(filename: str, raw_bytes: bytes) -> str:
    extension = os.path.splitext(filename)[1].lower()
    if extension in {".txt", ".csv", ".md", ".json", ".py", ".js", ".html", ".css"}:
        return clean_extracted_text(raw_bytes.decode("utf-8", errors="ignore"))

    if extension == ".rtf":
        return _extract_rtf_text(raw_bytes)

    if extension == ".pdf" and PdfReader:
        try:
            reader = PdfReader(io.BytesIO(raw_bytes))
            return clean_extracted_text("\n".join((page.extract_text() or "") for page in reader.pages))
        except Exception:
            pass
    if extension == ".pdf":
        return _extract_pdf_text_basic(raw_bytes)

    if extension in {".docx", ".doc"} and Document:
        try:
            document = Document(io.BytesIO(raw_bytes))
            return clean_extracted_text("\n".join(paragraph.text for paragraph in document.paragraphs))
        except Exception:
            pass
    if extension == ".docx":
        return clean_extracted_text(_extract_docx_text_basic(raw_bytes))

    if extension == ".xlsx":
        return clean_extracted_text(_extract_xlsx_text_basic(raw_bytes))

    if extension in {".xls", ".doc"}:
        return clean_extracted_text(raw_bytes.decode("latin-1", errors="ignore"))

    return ""


def build_fallback_summary(filename: str, mime_type: str, raw_bytes: bytes, extracted_text: str = "") -> str:
    extension = os.path.splitext(filename)[1].lower() or "unknown"
    approx_size_mb = len(raw_bytes) / (1024 * 1024)

    if extracted_text.strip():
        return summarise_text(extracted_text)

    if extension == ".pdf":
        if not PdfReader:
            return (
                f"This PDF file is {approx_size_mb:.2f} MB. Text extraction is not available yet because "
                "the PDF parser library is not installed in the current environment."
            )
        return (
            f"This PDF file is {approx_size_mb:.2f} MB, but no readable text was extracted. "
            "It may be a scanned or image-based PDF and would need OCR for a richer summary."
        )

    if extension in {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp"} or mime_type.startswith("image/"):
        return (
            f"This is an image file ({extension.replace('.', '').upper()}) of about {approx_size_mb:.2f} MB. "
            "Image summarization currently falls back to metadata because OCR/image-captioning is not configured."
        )

    if extension in {".doc", ".docx"}:
        if not Document:
            return (
                f"This document file is {approx_size_mb:.2f} MB. DOC/DOCX text extraction is not available yet "
                "because the document parser library is not installed."
            )
        return f"This document file is {approx_size_mb:.2f} MB, but no readable text was extracted from it."

    if extension in {".xls", ".xlsx", ".xlsm"}:
        return (
            f"This spreadsheet file is {approx_size_mb:.2f} MB. "
            "The summary is generated from extracted cell content when available."
        )

    if extension == ".rtf":
        return (
            f"This RTF document is {approx_size_mb:.2f} MB. "
            "The summary is generated from extracted rich-text content when available."
        )

    if mime_type.startswith("video/"):
        return f"This is a video file of about {approx_size_mb:.2f} MB. Video transcript-based summarization is not enabled yet."

    return (
        f"This {extension.replace('.', '').upper()} file is about {approx_size_mb:.2f} MB. "
        "No readable text content was available, so this is a metadata-based summary."
    )


def openai_is_configured() -> bool:
    return bool(getattr(settings, "OPENAI_API_KEY", "").strip())


def _call_openai_responses(system_prompt: str, user_prompt: str) -> str:
    api_key = getattr(settings, "OPENAI_API_KEY", "").strip()
    if not api_key:
        raise ValueError("OpenAI API key is not configured.")

    response = requests.post(
        "https://api.openai.com/v1/responses",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        json={
            "model": getattr(settings, "OPENAI_MODEL", "gpt-5.4-mini"),
            "input": [
                {"role": "system", "content": [{"type": "input_text", "text": system_prompt}]},
                {"role": "user", "content": [{"type": "input_text", "text": user_prompt}]},
            ],
        },
        timeout=OPENAI_TIMEOUT_SECONDS,
    )
    response.raise_for_status()
    payload = response.json()

    output_text = payload.get("output_text", "").strip()
    if output_text:
        return output_text

    fragments = []
    for item in payload.get("output", []):
        for content in item.get("content", []):
            text = content.get("text")
            if text:
                fragments.append(text)
    return "\n".join(fragments).strip()


def _normalize_image_ai_payload(payload: dict | None) -> dict:
    payload = payload or {}
    answer = clean_extracted_text(str(payload.get("answer", "")).strip())
    text_found = clean_extracted_text(str(payload.get("text_found", "")).strip())
    description = clean_extracted_text(str(payload.get("description", "")).strip())
    confidence = str(payload.get("confidence", "low")).strip().lower()
    if confidence not in {"high", "medium", "low"}:
        confidence = "low"

    if not description and text_found:
        description = f"The image contains readable text such as: {text_found[:240]}"
    if not answer and description:
        answer = description
    if not answer:
        answer = "Unable to analyze image"

    return {
        "answer": answer[:1500],
        "text_found": text_found[:1200],
        "description": description[:1500],
        "confidence": confidence,
    }


def ask_ai_from_image(image_bytes: bytes, filename: str, question: str, mime_type: str | None = None) -> dict:
    api_key = getattr(settings, "OPENAI_API_KEY", "").strip()
    resolved_mime = mime_type or mimetypes.guess_type(filename)[0] or "image/png"
    data_url = f"data:{resolved_mime};base64,{base64.b64encode(image_bytes).decode('ascii')}"

    fallback = {
        "answer": "Unable to analyze image",
        "text_found": "",
        "description": "Unable to analyze image",
        "confidence": "low",
    }

    if not api_key:
        logger.warning("Ask-image requested without OPENAI_API_KEY configured.")
        return fallback

    prompt = (
        "You are an advanced AI that can understand images.\n\n"
        "Instructions:\n"
        "- Carefully analyze the provided image.\n"
        "- Extract any visible text.\n"
        "- If text is unclear or missing, describe the image in detail.\n"
        "- Answer the user's question based on the image content.\n"
        "- Never say you cannot read the image unless it is completely blank.\n\n"
        "Return JSON:\n\n"
        "{\n"
        '  "answer": "...",\n'
        '  "text_found": "...",\n'
        '  "description": "...",\n'
        '  "confidence": "high | medium | low"\n'
        "}"
    )

    payload = {
        "model": "gpt-4.1",
        "response_format": {"type": "json_object"},
        "messages": [
            {
                "role": "system",
                "content": prompt,
            },
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": f"User question: {question.strip() or 'Describe this image clearly.'}",
                    },
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": data_url,
                        },
                    },
                ],
            }
        ],
    }

    try:
        response = requests.post(
            "https://api.openai.com/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=OPENAI_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        data = response.json()
        logger.info("ask-image OpenAI response received for %s", filename)
        content = (
            data.get("choices", [{}])[0]
            .get("message", {})
            .get("content", "")
        )
        parsed = json.loads(content) if content else {}
        return _normalize_image_ai_payload(parsed)
    except Exception as exc:
        logger.exception("ask-image OpenAI request failed for %s: %s", filename, exc)
        return fallback


def generate_ai_summary(filename: str, text: str, fallback_summary: str) -> str:
    clean = clean_extracted_text(text)
    if not clean:
        return fallback_summary

    if not openai_is_configured():
        return fallback_summary

    system_prompt = (
        "You are a helpful document assistant. Write a concise but natural summary of the file. "
        "Explain the document like ChatGPT would: clear, direct, and easy to scan. "
        "Mention the document purpose, major topics, and notable details. Do not invent facts."
    )
    user_prompt = (
        f"Filename: {filename}\n\n"
        "Document content:\n"
        f"{clean[:12000]}"
    )
    try:
        return _call_openai_responses(system_prompt, user_prompt)[:1200]
    except Exception:
        return fallback_summary


def generate_ai_search_brief(query: str, files: list[UploadedFile]) -> str:
    if not files:
        return "I could not find a strong match for that request yet. Try a more specific topic, filename, or phrase from the document."

    snippets = []
    for file_obj in files[:5]:
        snippets.append(
            f"- {file_obj.display_name}: {clean_extracted_text(file_obj.summary)[:240]}"
        )

    fallback = (
        "Top matches: " +
        "; ".join(f"{file_obj.display_name} ({file_obj.file_extension or 'file'})" for file_obj in files[:3])
    )

    if not openai_is_configured():
        return fallback

    system_prompt = (
        "You are an AI search assistant inside a secure file manager. "
        "Explain search results conversationally like ChatGPT. "
        "Summarize why the top files match the request and suggest what the user should open first."
    )
    user_prompt = (
        f"User request: {query}\n\n"
        "Top matching files:\n"
        + "\n".join(snippets)
    )
    try:
        return _call_openai_responses(system_prompt, user_prompt)[:1000]
    except Exception:
        return fallback


def summarise_text(text: str, max_sentences: int = 3) -> str:
    clean = re.sub(r"\s+", " ", clean_extracted_text(text)).strip()
    if not clean:
        return "No text could be extracted from this file."

    lines = [line.strip(" -\t") for line in clean_extracted_text(text).splitlines() if line.strip()]
    meaningful_lines = [
        line for line in lines
        if len(re.findall(r"\b[a-zA-Z]{3,}\b", line)) >= 3
        and not re.fullmatch(r"(?:[A-Za-z0-9 ()/_-]+;){3,}", line)
    ]
    if meaningful_lines:
        title = meaningful_lines[0].strip(" .:-")
        detail_lines = []
        for line in meaningful_lines[1:8]:
            normalized = line.strip(" .:-")
            if normalized and normalized.lower() != title.lower():
                detail_lines.append(normalized)
            if len(detail_lines) == 3:
                break

        if title and detail_lines:
            first_detail = detail_lines[0][:180].rstrip(" .")
            remaining = [item[:160].rstrip(" .") for item in detail_lines[1:3]]
            summary = f"This document appears to be about {title}. It covers {first_detail}."
            if remaining:
                summary += " It also mentions " + "; ".join(remaining) + "."
            if len(summary) >= 80:
                return summary[:600]

    sentences = re.split(r"(?<=[.!?])\s+", clean)
    if len(sentences) <= max_sentences:
        return clean[:600]

    words = [word.lower() for word in re.findall(r"\b[a-zA-Z]{3,}\b", clean) if word.lower() not in STOP_WORDS]
    frequencies = Counter(words)
    ranked = []
    for sentence in sentences:
        sentence_words = [word.lower() for word in re.findall(r"\b[a-zA-Z]{3,}\b", sentence)]
        score = sum(frequencies[word] for word in sentence_words)
        ranked.append((score, sentence))
    top_sentences = [sentence for _, sentence in sorted(ranked, key=lambda item: item[0], reverse=True)[:max_sentences]]
    ordered = [sentence for sentence in sentences if sentence in top_sentences]
    return " ".join(ordered)[:600]


def detect_sensitive_data(text: str):
    findings = {}
    for label, pattern in SENSITIVE_PATTERNS.items():
        matches = re.findall(pattern, text, re.IGNORECASE)
        if matches:
            findings[label] = matches[:10]
    return findings


def infer_tags(filename: str, text: str, mime_type: str) -> list[str]:
    tokens = re.findall(r"\b[a-zA-Z]{4,}\b", text.lower())
    candidates = [token for token in tokens if token not in STOP_WORDS]
    most_common = [token for token, _ in Counter(candidates).most_common(5)]
    extension = os.path.splitext(filename)[1].replace(".", "").lower()
    tags = set(most_common)
    if extension:
        tags.add(extension)
    if mime_type.startswith("image/"):
        tags.add("image")
    elif mime_type.startswith("video/"):
        tags.add("video")
    elif "pdf" in mime_type:
        tags.add("pdf")
    elif "word" in mime_type or extension in {"doc", "docx"}:
        tags.add("document")
    return sorted(tags)


def _load_embedding_model():
    global _EMBEDDING_MODEL
    if _EMBEDDING_MODEL is None and SentenceTransformer:
        try:
            _EMBEDDING_MODEL = SentenceTransformer("all-MiniLM-L6-v2")
        except Exception:
            _EMBEDDING_MODEL = False
    return _EMBEDDING_MODEL


def embed_text(text: str) -> list[float]:
    text = (text or "")[:2000]
    model = _load_embedding_model()
    if model and model is not False:
        try:
            return model.encode(text).tolist()
        except Exception:
            pass

    words = [word.lower() for word in re.findall(r"\b[a-zA-Z]{3,}\b", text) if word.lower() not in STOP_WORDS]
    bag = Counter(words)
    vocab = ["pdf", "image", "report", "invoice", "project", "notes", "design", "code", "resume", "contract"]
    return [float(bag.get(term, 0)) for term in vocab]


def cosine_similarity(vector_a: Iterable[float], vector_b: Iterable[float]) -> float:
    a = list(vector_a)
    b = list(vector_b)
    if not a or not b or len(a) != len(b):
        return 0.0
    numerator = sum(x * y for x, y in zip(a, b))
    magnitude_a = sum(x * x for x in a) ** 0.5
    magnitude_b = sum(y * y for y in b) ** 0.5
    if not magnitude_a or not magnitude_b:
        return 0.0
    return numerator / (magnitude_a * magnitude_b)


def semantic_search(query: str, files):
    query_embedding = embed_text(query)
    scored = []
    for file_obj in files:
        haystack = " ".join([file_obj.display_name, file_obj.summary, " ".join(file_obj.tags)])
        lexical_bonus = sum(1 for token in query.lower().split() if token in haystack.lower())
        score = cosine_similarity(query_embedding, file_obj.embedding or []) + (lexical_bonus * 0.08)
        scored.append((score, file_obj))
    return [item[1] for item in sorted(scored, key=lambda item: item[0], reverse=True) if item[0] > 0]


def _split_text_blocks(text: str, max_chars: int = 420) -> list[str]:
    blocks: list[str] = []
    for paragraph in re.split(r"\n\s*\n", clean_extracted_text(text)):
        paragraph = re.sub(r"\s+", " ", paragraph).strip()
        if not paragraph:
            continue

        if len(paragraph) <= max_chars:
            blocks.append(paragraph)
            continue

        current = ""
        for sentence in re.split(r"(?<=[.!?])\s+", paragraph):
            sentence = sentence.strip()
            if not sentence:
                continue
            candidate = f"{current} {sentence}".strip()
            if current and len(candidate) > max_chars:
                blocks.append(current)
                current = sentence
            else:
                current = candidate
        if current:
            blocks.append(current)

    if not blocks:
        blocks.append(re.sub(r"\s+", " ", text).strip()[:max_chars])
    return blocks


def _tokenize_for_qa(value: str) -> set[str]:
    return {
        token.lower()
        for token in re.findall(r"\b[a-zA-Z]{3,}\b", value or "")
        if token.lower() not in STOP_WORDS
    }


def _is_overview_question(question: str) -> bool:
    normalized = re.sub(r"\s+", " ", (question or "").lower()).strip()
    if not normalized:
        return True

    overview_phrases = (
        "what is inside",
        "what is this",
        "what is this?",
        "what is this file",
        "what is this document",
        "what inside",
        "what's inside",
        "whats inside",
        "what does this file contain",
        "what does this document contain",
        "tell me about",
        "about this doc",
        "about this file",
        "summarize",
        "summary",
        "overview",
        "main points",
    )
    if any(phrase in normalized for phrase in overview_phrases):
        return True
    return normalized in {"what is it", "what is this", "explain this", "describe this"}


def _sentence_windows(text: str, window_size: int = 3) -> list[str]:
    sentences = [
        sentence.strip()
        for sentence in re.split(r"(?<=[.!?])\s+", clean_extracted_text(text))
        if sentence.strip()
    ]
    windows = []
    for index in range(len(sentences)):
        windows.append(" ".join(sentences[index:index + window_size]))
    return windows


def _score_block(question_tokens: set[str], block: str, index: int) -> tuple[int, int, int, int]:
    block_lower = block.lower()
    block_tokens = _tokenize_for_qa(block)
    overlap = len(question_tokens & block_tokens)
    rare_overlap = len((question_tokens & block_tokens) - {"document", "file", "docs"})
    exact_phrase_bonus = 1 if any(token in block_lower for token in question_tokens if len(token) > 4) else 0
    number_bonus = 1 if re.search(r"\d", block) else 0
    return (overlap, rare_overlap, exact_phrase_bonus, number_bonus - index)


def answer_question_from_text(question: str, text: str) -> str:
    clean = clean_extracted_text(text or "")
    if not clean:
        return "I could not extract readable text from this file yet."

    if _is_overview_question(question):
        return summarise_text(clean, max_sentences=3)

    question_tokens = _tokenize_for_qa(question)
    blocks = _split_text_blocks(clean) + _sentence_windows(clean, window_size=3)
    ranked: list[tuple[tuple[int, int, int, int], str]] = []

    for index, block in enumerate(blocks):
        ranked.append((_score_block(question_tokens, block, index), block))

    best_score, best_block = max(ranked, key=lambda item: item[0], default=((0, 0, 0, 0), ""))
    if best_score[0] == 0:
        return (
            "I could not find a direct answer in the extracted text, but here is the document overview: "
            f"{summarise_text(clean, max_sentences=2)}"
        )[:700]

    companion_blocks: list[str] = []
    for _, block in sorted(ranked, key=lambda item: item[0], reverse=True):
        if block != best_block and block not in companion_blocks:
            companion_blocks.append(block)
        if len(companion_blocks) == 2:
            break

    answer_parts = [best_block]
    for block in companion_blocks:
        candidate = " ".join(answer_parts + [block])
        if len(candidate) <= 900:
            answer_parts.append(block)
    return clean_extracted_text(" ".join(answer_parts))[:900]


def answer_question_with_ai(filename: str, question: str, text: str) -> str:
    clean = clean_extracted_text(text)
    if not clean:
        return "I could not extract readable text from this file yet."

    fallback = answer_question_from_text(question, clean)
    if not openai_is_configured():
        return fallback

    system_prompt = (
        "You are a document copilot. Answer questions about the file like ChatGPT or Codex would: "
        "be natural, grounded in the document, and direct. "
        "If the answer is missing from the file, say that clearly and then give the most relevant context."
    )
    user_prompt = (
        f"Filename: {filename}\n"
        f"Question: {question}\n\n"
        "Document content:\n"
        f"{clean[:15000]}"
    )
    try:
        return _call_openai_responses(system_prompt, user_prompt)[:1500]
    except Exception:
        return fallback


def compress_image(raw_bytes: bytes, target_bytes: int | None, filename: str):
    if not Image:
        return raw_bytes, {"method": "original", "reason": "Pillow not installed"}
    image = Image.open(io.BytesIO(raw_bytes))
    output = io.BytesIO()
    quality = 90
    extension = os.path.splitext(filename)[1].lower()
    if extension in {".jpg", ".jpeg"}:
        image = image.convert("RGB")
        save_kwargs = {"format": "JPEG", "optimize": True}
    else:
        save_kwargs = {"format": image.format or "PNG", "optimize": True}
    best = raw_bytes
    while quality >= 20:
        output.seek(0)
        output.truncate(0)
        if save_kwargs["format"] == "JPEG":
            image.save(output, quality=quality, **save_kwargs)
        else:
            image.save(output, **save_kwargs)
        candidate = output.getvalue()
        best = candidate
        if not target_bytes or len(candidate) <= target_bytes:
            break
        quality -= 10
    return best, {"method": "image_quality", "quality": quality}


def compress_pdf(raw_bytes: bytes, target_bytes: int | None):
    if not PdfReader or not PdfWriter:
        return compress_generic(raw_bytes, "document.pdf")
    try:
        reader = PdfReader(io.BytesIO(raw_bytes))
        writer = PdfWriter()
        for page in reader.pages:
            writer.add_page(page)
        output = io.BytesIO()
        writer.write(output)
        candidate = output.getvalue()
        if target_bytes and len(candidate) > target_bytes:
            return raw_bytes, {"method": "original", "reason": "target too aggressive for lossless pdf compression"}
        return candidate, {"method": "pdf_rewrite"}
    except Exception as exc:
        return raw_bytes, {"method": "original", "reason": str(exc)}


def compress_generic(raw_bytes: bytes, filename: str):
    deflated = zlib.compress(raw_bytes, level=9)
    if len(deflated) < len(raw_bytes):
        return deflated, {"method": "deflate_stream"}

    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        archive.writestr(normalise_filename(filename), raw_bytes)
    zipped = output.getvalue()
    if len(zipped) < len(raw_bytes):
        return zipped, {"method": "zip_archive"}
    return raw_bytes, {"method": "original", "reason": "file is already optimized or incompressible"}


def choose_auto_compression(filename: str, mime_type: str):
    extension = os.path.splitext(filename)[1].lower()
    if mime_type.startswith("image/") or extension in {".png", ".jpg", ".jpeg"}:
        return "image"
    if extension == ".pdf":
        return "pdf"
    if mime_type.startswith("video/") or extension in {".mp4", ".mov", ".avi", ".mkv"}:
        return "video"
    return "generic"


def compress_content(raw_bytes: bytes, filename: str, mime_type: str, target_bytes: int | None, mode: str = "auto"):
    chosen_mode = choose_auto_compression(filename, mime_type) if mode == "auto" else mode
    if chosen_mode == "image":
        content, meta = compress_image(raw_bytes, target_bytes, filename)
    elif chosen_mode == "pdf":
        content, meta = compress_pdf(raw_bytes, target_bytes)
    elif chosen_mode == "video":
        content, meta = raw_bytes, {"method": "video_passthrough", "reason": "Install FFmpeg for bitrate-based video compression"}
    else:
        content, meta = compress_generic(raw_bytes, filename)
    if len(content) >= len(raw_bytes):
        content = raw_bytes
        meta = {
            "method": "original",
            "reason": meta.get("reason", "compression would increase file size"),
        }
    meta["mode"] = chosen_mode
    return content, meta


def target_size_to_bytes(size_value, unit):
    if not size_value:
        return None
    multiplier = 1024 * 1024 if unit == "MB" else 1024 * 1024 * 1024
    return int(float(size_value) * multiplier)


def build_file_payload(upload, target_size=None, target_unit="MB", compression_mode="auto"):
    original_name = normalise_filename(upload.name)
    raw_bytes = upload.read()
    mime_type, extension = guess_mime_and_extension(original_name)
    target_bytes = target_size_to_bytes(target_size, target_unit)
    compressed_bytes, compression_meta = compress_content(
        raw_bytes,
        original_name,
        mime_type,
        target_bytes,
        compression_mode,
    )
    encrypted_bytes = encrypt_bytes(compressed_bytes)
    extracted_text = extract_text_from_file(original_name, raw_bytes)
    fallback_summary = build_fallback_summary(original_name, mime_type, raw_bytes, extracted_text)
    summary = generate_ai_summary(original_name, extracted_text, fallback_summary)
    sensitive_matches = detect_sensitive_data(extracted_text)
    embedding = embed_text(f"{original_name}\n{summary}\n{extracted_text[:2000]}")
    tags = infer_tags(original_name, extracted_text, mime_type)
    payload = {
        "content_file": ContentFile(encrypted_bytes, name=original_name),
        "original_name": original_name,
        "mime_type": mime_type,
        "file_extension": extension,
        "file_size": len(raw_bytes),
        "compressed_size": len(compressed_bytes),
        "compression_ratio": round(len(compressed_bytes) / max(len(raw_bytes), 1), 3),
        "compression_target_bytes": target_bytes,
        "compression_mode": compression_meta.get("mode", compression_mode),
        "tags": tags,
        "summary": summary,
        "extracted_text_encrypted": encrypt_text(extracted_text),
        "sensitive_matches": sensitive_matches,
        "is_sensitive": bool(sensitive_matches),
        "content_hash": compute_hash(raw_bytes),
        "embedding": embedding,
        "binary_preview": create_binary_preview(raw_bytes),
        "compression_meta": compression_meta,
        "saved_bytes": max(len(raw_bytes) - len(compressed_bytes), 0),
        "decrypted_bytes": compressed_bytes,
        "raw_bytes": raw_bytes,
    }
    return payload


def reprocess_file_content(file_obj: UploadedFile):
    raw_bytes = prepare_download_bytes(file_obj)
    extracted_text = extract_text_from_file(file_obj.original_name or file_obj.display_name, raw_bytes)
    fallback_summary = build_fallback_summary(
        file_obj.original_name or file_obj.display_name,
        file_obj.mime_type or "application/octet-stream",
        raw_bytes,
        extracted_text,
    )
    summary = generate_ai_summary(file_obj.original_name or file_obj.display_name, extracted_text, fallback_summary)
    file_obj.summary = summary
    file_obj.extracted_text_encrypted = encrypt_text(extracted_text)
    file_obj.sensitive_matches = detect_sensitive_data(extracted_text)
    file_obj.is_sensitive = bool(file_obj.sensitive_matches)
    file_obj.tags = infer_tags(file_obj.original_name or file_obj.display_name, extracted_text, file_obj.mime_type or "")
    file_obj.embedding = embed_text(f"{file_obj.display_name}\n{summary}\n{extracted_text[:2000]}")
    file_obj.binary_preview = create_binary_preview(raw_bytes)
    file_obj.save(
        update_fields=[
            "summary",
            "extracted_text_encrypted",
            "sensitive_matches",
            "is_sensitive",
            "tags",
            "embedding",
            "binary_preview",
            "updated_at",
        ]
    )
    return file_obj


def read_decrypted_file(file_obj: UploadedFile) -> bytes:
    file_obj.file.open("rb")
    try:
        encrypted = file_obj.file.read()
    finally:
        file_obj.file.close()
    return decrypt_bytes(encrypted)


def prepare_download_bytes(file_obj: UploadedFile) -> bytes:
    content = read_decrypted_file(file_obj)
    if file_obj.compression_mode == "generic":
        try:
            return zlib.decompress(content)
        except zlib.error:
            pass
        try:
            with zipfile.ZipFile(io.BytesIO(content), "r") as archive:
                members = archive.namelist()
                if members:
                    return archive.read(members[0])
        except zipfile.BadZipFile:
            return content
    return content


def create_file_version(file_obj: UploadedFile, notes: str = ""):
    previous_version = file_obj.version
    content = read_decrypted_file(file_obj)
    encrypted = encrypt_bytes(content)
    version_name = f"{normalise_filename(file_obj.original_name or file_obj.display_name)}.v{previous_version}"
    FileVersion.objects.create(
        uploaded_file=file_obj,
        version_number=previous_version,
        title=file_obj.title or file_obj.display_name,
        file=ContentFile(encrypted, name=version_name),
        file_size=file_obj.compressed_size or file_obj.file_size,
        notes=notes,
    )


def log_activity(user, action: str, uploaded_file=None, **metadata):
    FileActivity.objects.create(
        user=user,
        uploaded_file=uploaded_file,
        action=action,
        metadata=metadata,
    )


def get_storage_stats(user):
    totals = user.uploaded_files.aggregate(
        total=Sum("compressed_size"),
        original=Sum("file_size"),
    )
    used_bytes = totals["total"] or 0
    original_bytes = totals["original"] or 0
    quota_bytes = user.profile.storage_quota_bytes
    percentage = round((used_bytes / quota_bytes) * 100, 1) if quota_bytes else 0
    return {
        "used_bytes": used_bytes,
        "original_bytes": original_bytes,
        "saved_bytes": max(original_bytes - used_bytes, 0),
        "quota_bytes": quota_bytes,
        "used_percent": min(percentage, 100),
    }


def get_recent_activity(user, limit=8):
    return user.file_activities.select_related("uploaded_file")[:limit]


def get_recommendations(user, limit=4):
    recent_ids = (
        user.file_activities.filter(action__in=["download", "chat", "summarize"])
        .values("uploaded_file")
        .annotate(score=Count("id"))
        .order_by("-score")
    )
    ids = [item["uploaded_file"] for item in recent_ids if item["uploaded_file"]][:limit]
    if ids:
        return list(UploadedFile.objects.filter(id__in=ids, user=user))

    recent_cutoff = timezone.now() - timedelta(days=14)
    return list(
        UploadedFile.objects.filter(user=user, uploaded_at__gte=recent_cutoff)
        .order_by("-uploaded_at")[:limit]
    )


def detect_duplicates(user, uploaded_file: UploadedFile):
    duplicates = UploadedFile.objects.filter(
        user=user,
    ).filter(
        Q(content_hash=uploaded_file.content_hash) |
        Q(embedding__isnull=False)
    ).exclude(id=uploaded_file.id)
    similar = []
    for candidate in duplicates:
        similarity = cosine_similarity(uploaded_file.embedding or [], candidate.embedding or [])
        if candidate.content_hash == uploaded_file.content_hash or similarity >= 0.95:
            similar.append(
                {
                    "id": candidate.id,
                    "title": candidate.display_name,
                    "similarity": round(max(similarity, 1.0 if candidate.content_hash == uploaded_file.content_hash else similarity), 3),
                }
            )
    return similar[:5]
