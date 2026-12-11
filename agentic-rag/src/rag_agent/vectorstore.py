from langchain_chroma import Chroma
from langchain_ollama import OllamaEmbeddings
from langchain_text_splitters import RecursiveCharacterTextSplitter

from .config import (
    CHUNK_OVERLAP,
    CHUNK_SIZE,
    DB_DIR,
    EMBED_BATCH_SIZE,
    EMBED_MODEL,
)
from .documents import load_documents


def get_vectorstore() -> Chroma:
    # Embeddings for indexing/search
    embeddings = OllamaEmbeddings(model=EMBED_MODEL)
    vs = Chroma(persist_directory=DB_DIR, embedding_function=embeddings)

    # Reuse existing DB if it has data.
    # Delete ./db to force a re-index after adding/changing documents OR after changing CHUNK_SIZE, CHUNK_OVERLAP, or EMBED_MODEL.
    if vs._collection.count() > 0:
        print(f"Reusing existing data {DB_DIR} for embeddings...")
        return vs

    docs = load_documents()
    print(f"Loaded {len(docs)} documents. Splitting...")

    chunks = RecursiveCharacterTextSplitter(
        chunk_size=CHUNK_SIZE,
        chunk_overlap=CHUNK_OVERLAP,
    ).split_documents(docs)
    print(f"Created {len(chunks)} chunks. Building vectorstore...")

    # Embed in small batches so a single Ollama runner hiccup doesn't lose everything
    for i in range(0, len(chunks), EMBED_BATCH_SIZE):
        vs.add_documents(chunks[i:i + EMBED_BATCH_SIZE])
        print(f"Embedded {min(i + EMBED_BATCH_SIZE, len(chunks))}/{len(chunks)} chunks")
    print(f"Vectorstore built with {len(chunks)} chunks.")
    return vs
