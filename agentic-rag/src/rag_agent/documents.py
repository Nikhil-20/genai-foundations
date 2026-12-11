from pathlib import Path

from langchain_core.documents import Document
from pypdf import PdfReader

from .config import DOCS_DIR


def load_documents() -> list[Document]:
    docs = []

    # Walk all files under DOCS_DIR
    for path in Path(DOCS_DIR).rglob("*"):
        suffix = path.suffix.lower()

        # Load markdown/text files
        if suffix in {".md", ".txt"}:
            text = path.read_text(encoding="utf-8", errors="ignore")
        # Extract text from PDFs
        elif suffix == ".pdf":
            text = "\n".join(page.extract_text() or "" for page in PdfReader(str(path)).pages)
        else:
            continue

        docs.append(Document(page_content=text, metadata={"source": str(path)}))

    return docs
