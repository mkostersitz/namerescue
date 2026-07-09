"""Canonical type ids, MIME map, and extension map.

The canonical id is the single key used throughout the pipeline. Extractors
declare which canonical ids they handle; ``identify`` maps every file to one.
"""

from __future__ import annotations

UNKNOWN = "unknown"

# canonical id -> (mime, preferred extension)
TYPE_INFO: dict[str, tuple[str, str]] = {
    # modern office (OOXML)
    "docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", ".docx"),
    "xlsx": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", ".xlsx"),
    "pptx": ("application/vnd.openxmlformats-officedocument.presentationml.presentation", ".pptx"),
    # legacy office (OLE) + rtf
    "doc": ("application/msword", ".doc"),
    "xls": ("application/vnd.ms-excel", ".xls"),
    "ppt": ("application/vnd.ms-powerpoint", ".ppt"),
    "rtf": ("application/rtf", ".rtf"),
    # pdf
    "pdf": ("application/pdf", ".pdf"),
    # audio
    "mp3": ("audio/mpeg", ".mp3"),
    "flac": ("audio/flac", ".flac"),
    "m4a": ("audio/mp4", ".m4a"),
    "ogg": ("audio/ogg", ".ogg"),
    "wav": ("audio/wav", ".wav"),
    "wma": ("audio/x-ms-wma", ".wma"),
    # images
    "jpg": ("image/jpeg", ".jpg"),
    "png": ("image/png", ".png"),
    "gif": ("image/gif", ".gif"),
    "tiff": ("image/tiff", ".tiff"),
    "heic": ("image/heic", ".heic"),
    "bmp": ("image/bmp", ".bmp"),
    "webp": ("image/webp", ".webp"),
    # video
    "mp4": ("video/mp4", ".mp4"),
    "mkv": ("video/x-matroska", ".mkv"),
    "avi": ("video/x-msvideo", ".avi"),
    "mov": ("video/quicktime", ".mov"),
    "wmv": ("video/x-ms-wmv", ".wmv"),
    # email
    "eml": ("message/rfc822", ".eml"),
    "msg": ("application/vnd.ms-outlook", ".msg"),
    # text family
    "txt": ("text/plain", ".txt"),
    "csv": ("text/csv", ".csv"),
    "html": ("text/html", ".html"),
    "md": ("text/markdown", ".md"),
    "json": ("application/json", ".json"),
    "xml": ("application/xml", ".xml"),
    # archives
    "zip": ("application/zip", ".zip"),
    "7z": ("application/x-7z-compressed", ".7z"),
    "rar": ("application/vnd.rar", ".rar"),
    # fallback
    UNKNOWN: ("application/octet-stream", ""),
}

CANONICAL_TYPES: frozenset[str] = frozenset(TYPE_INFO)


def mime_for(type_id: str) -> str:
    return TYPE_INFO.get(type_id, TYPE_INFO[UNKNOWN])[0]


def ext_for(type_id: str) -> str:
    return TYPE_INFO.get(type_id, TYPE_INFO[UNKNOWN])[1]
