"""Word に埋め込まれた画像を、画面に出せるバイト列にする。

PNG・JPEG・GIF・WebP はそのまま返す。EMF は、中に入っている PDF の1ページを PNG にする。
絵にできないものは None。比較のキーには使わない。
"""

from __future__ import annotations

import io


def to_display(blob: bytes, content_type: str = "") -> tuple[bytes, str] | None:
    if not blob:
        return None
    sniffed = _sniff(blob)
    if sniffed:
        return blob, sniffed
    pdf = _embedded_pdf(blob)
    if pdf:
        png = _pdf_png(pdf)
        if png:
            return png, "image/png"
    if content_type.startswith("image/") and content_type not in {"image/x-emf", "image/emf"}:
        opened = _pillow_png(blob)
        if opened:
            return opened, "image/png"
    return None


def _sniff(blob: bytes) -> str:
    if blob.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if blob.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if blob.startswith(b"GIF87a") or blob.startswith(b"GIF89a"):
        return "image/gif"
    if blob.startswith(b"RIFF") and blob[8:12] == b"WEBP":
        return "image/webp"
    return ""


def _embedded_pdf(blob: bytes) -> bytes | None:
    start = blob.find(b"%PDF-")
    if start < 0:
        return None
    end = blob.rfind(b"%%EOF")
    if end < start:
        return None
    return blob[start : end + 5]


def _pdf_png(pdf: bytes) -> bytes | None:
    import pypdfium2 as pdfium

    document = None
    page = None
    bitmap = None
    try:
        document = pdfium.PdfDocument(pdf)
        if len(document) < 1:
            return None
        page = document[0]
        width, _height = page.get_size()
        scale = 1.5 if width <= 0 else min(1.5, 1400 / width)
        bitmap = page.render(scale=max(scale, 0.2))
        image = bitmap.to_pil()
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        return buffer.getvalue()
    except Exception:  # noqa: BLE001
        return None
    finally:
        if bitmap is not None:
            bitmap.close()
        if page is not None:
            page.close()
        if document is not None:
            document.close()


def _pillow_png(blob: bytes) -> bytes | None:
    from PIL import Image

    try:
        image = Image.open(io.BytesIO(blob))
        image.load()
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        return buffer.getvalue()
    except Exception:  # noqa: BLE001
        return None
