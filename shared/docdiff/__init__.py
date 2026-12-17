"""Word と文字入り PDF のブロック比較。"""

from .compare import compare_documents, read_images
from .errors import DocDiffError
from .export_xlsx import build_xlsx
from .preview import docx_to_pdf, locate_blocks
from .read_pdf import render_pdf_page

__all__ = [
    "DocDiffError",
    "build_xlsx",
    "compare_documents",
    "docx_to_pdf",
    "locate_blocks",
    "read_images",
    "render_pdf_page",
]
