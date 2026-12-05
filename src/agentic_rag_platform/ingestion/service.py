import hashlib
import os
import time
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Iterable, List

import docx2txt
import pypdf
from dotenv import load_dotenv
from langchain_core.documents import Document
from langchain_huggingface import HuggingFaceEmbeddings
from langchain_text_splitters import RecursiveCharacterTextSplitter
from pinecone import Pinecone, ServerlessSpec

from ..storage.active_namespace import ActiveNamespaceStore

load_dotenv()


class ConfigurationError(RuntimeError):
    pass


def _read_document(path: Path, data_dir: Path) -> Document:
    suffix = path.suffix.lower()
    if suffix == ".txt":
        content = path.read_text(encoding="utf-8", errors="ignore")
    elif suffix == ".pdf":
        reader = pypdf.PdfReader(str(path))
        content = "\n".join(page.extract_text() or "" for page in reader.pages)
    elif suffix == ".docx":
        content = docx2txt.process(str(path))
    else:
        raise ValueError(f"Unsupported document type: {suffix}")

    relative_source = path.relative_to(data_dir).as_posix()
    return Document(
        page_content=content,
        metadata={
            "source": relative_source,
            "title": path.stem,
            "document_type": suffix.lstrip("."),
            "date": "",
            "section": "",
            "doc_id": hashlib.sha256(relative_source.encode("utf-8")).hexdigest(),
            "doc_version": hashlib.sha256(content.encode("utf-8")).hexdigest(),
        },
    )


def load_documents(data_dir: Path) -> List[Document]:
    supported_extensions = {".txt", ".pdf", ".docx"}
    documents = []
    seen_versions = set()
    for path in sorted(data_dir.rglob("*")):
        if path.is_file() and path.suffix.lower() in supported_extensions:
            document = _read_document(path, data_dir)
            version = document.metadata["doc_version"]
            if version not in seen_versions:
                documents.append(document)
                seen_versions.add(version)
    return documents


def _vector_id(doc_id: str, doc_version: str, chunk_index: int, content: str) -> str:
    identity = f"{doc_id}:{doc_version}:{chunk_index}:{content}"
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


def _make_vectors(chunks: Iterable[Document], embeddings: HuggingFaceEmbeddings) -> List[dict]:
    vectors = []
    for chunk_index, doc in enumerate(chunks):
        metadata = doc.metadata
        content = doc.page_content
        vectors.append(
            {
                "id": _vector_id(
                    metadata["doc_id"],
                    metadata["doc_version"],
                    chunk_index,
                    content,
                ),
                "values": embeddings.embed_query(content),
                "metadata": {
                    "source": metadata["source"],
                    "title": metadata["title"],
                    "document_type": metadata["document_type"],
                    "date": metadata["date"],
                    "section": metadata["section"],
                    "doc_id": metadata["doc_id"],
                    "doc_version": metadata["doc_version"],
                    "chunk_index": chunk_index,
                    "content": content,
                },
            }
        )
    return vectors


def _wait_for_namespace_vectors(
    index: object,
    namespace: str,
    expected_count: int,
    timeout_seconds: float,
) -> None:
    deadline = time.monotonic() + timeout_seconds
    while True:
        stats = index.describe_index_stats()
        namespaces = (
            stats.get("namespaces")
            if isinstance(stats, Mapping)
            else getattr(stats, "namespaces", None)
        )
        if not isinstance(namespaces, Mapping):
            raise RuntimeError("Pinecone returned invalid index namespace statistics.")
        namespace_stats = namespaces.get(namespace)
        actual_count = (
            namespace_stats.get("vector_count")
            if isinstance(namespace_stats, Mapping)
            else getattr(namespace_stats, "vector_count", 0)
        )
        if not isinstance(actual_count, int) or isinstance(actual_count, bool):
            raise RuntimeError("Pinecone returned an invalid namespace vector count.")
        if actual_count == expected_count:
            return
        if time.monotonic() >= deadline:
            raise TimeoutError(
                f"Staging namespace validation timed out "
                f"(expected {expected_count} vectors, found {actual_count})."
            )
        time.sleep(min(1.0, max(0.0, deadline - time.monotonic())))


def promote_staged_namespace(
    index: object,
    namespace_store: ActiveNamespaceStore,
    staging_namespace: str,
    expected_count: int,
    timeout_seconds: float = 60.0,
) -> None:
    _wait_for_namespace_vectors(index, staging_namespace, expected_count, timeout_seconds)
    namespace_store.promote(staging_namespace)


def ingest() -> int:
    pinecone_api_key = os.getenv("PINECONE_API_KEY")
    if not pinecone_api_key:
        raise ConfigurationError("PINECONE_API_KEY must be configured.")

    data_dir = Path(os.getenv("DATA_DIR", "./data_source")).expanduser().resolve()
    if not data_dir.is_dir():
        raise ConfigurationError(f"DATA_DIR is not an existing directory: {data_dir}")

    index_name = os.getenv("INDEX_NAME", "agentic-rag-poc")
    namespace = os.getenv("PINECONE_NAMESPACE", "portfolio-documents")
    documents = load_documents(data_dir)
    if not documents:
        raise ConfigurationError(f"No supported documents found in DATA_DIR: {data_dir}")

    splitter = RecursiveCharacterTextSplitter(
        chunk_size=1000, chunk_overlap=200, length_function=len
    )
    chunks = splitter.split_documents(documents)
    embeddings = HuggingFaceEmbeddings(model_name=os.getenv("EMBEDDING_MODEL", "all-MiniLM-L6-v2"))
    vectors = _make_vectors(chunks, embeddings)
    if not vectors:
        raise ConfigurationError(f"No searchable text was extracted from DATA_DIR: {data_dir}")

    pinecone = Pinecone(api_key=pinecone_api_key)
    if index_name not in pinecone.list_indexes().names():
        pinecone.create_index(
            name=index_name,
            dimension=384,
            metric="cosine",
            spec=ServerlessSpec(cloud="aws", region=os.getenv("PINECONE_REGION", "us-east-1")),
        )
    index = pinecone.Index(index_name)

    staging_namespace = f"{namespace}-staging-{uuid.uuid4().hex}"
    if len(staging_namespace) > 512:
        raise ConfigurationError("PINECONE_NAMESPACE is too long to create a staging namespace.")
    for start in range(0, len(vectors), 100):
        index.upsert(vectors=vectors[start : start + 100], namespace=staging_namespace)
    namespace_store = ActiveNamespaceStore(
        os.getenv("ACTIVE_NAMESPACE_FILE", ".state/active_namespace.json")
    )
    promote_staged_namespace(
        index,
        namespace_store,
        staging_namespace,
        len(vectors),
        float(os.getenv("INGEST_VALIDATION_TIMEOUT_SECONDS", "60")),
    )
    return len(vectors)


def main() -> None:
    count = ingest()
    print(f"Ingested {count} chunks into the configured Pinecone namespace.")


if __name__ == "__main__":
    main()
