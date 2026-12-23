import hashlib
import json
from datetime import datetime, timezone

import httpx
import numpy as np
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from .config import settings
from .db import Base, get_db
from .models import User
from .security import verified_user


router = APIRouter(prefix="/knowledge", tags=["Knowledge Base"])


def now():
    return datetime.now(timezone.utc)


# --------------------------------------------------
# Database tables
# --------------------------------------------------

class KnowledgeDocument(Base):
    __tablename__ = "knowledge_documents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    file_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    page_count: Mapped[int] = mapped_column(Integer, default=0)
    chunk_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now
    )


class KnowledgeChunk(Base):
    __tablename__ = "knowledge_chunks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    document_id: Mapped[int] = mapped_column(
        ForeignKey("knowledge_documents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    embedding: Mapped[str] = mapped_column(Text, nullable=False)


# --------------------------------------------------
# PDF processing
# --------------------------------------------------

def split_text(text: str) -> list[str]:
    size = settings.knowledge_chunk_size
    overlap = settings.knowledge_chunk_overlap

    if size <= 0 or overlap < 0 or overlap >= size:
        raise ValueError("Invalid knowledge chunk settings.")

    text = " ".join(text.split())
    chunks = []

    start = 0
    while start < len(text):
        end = min(start + size, len(text))
        chunk = text[start:end].strip()

        if chunk:
            chunks.append(chunk)

        if end >= len(text):
            break

        start = end - overlap

    return chunks


def extract_pdf(data: bytes) -> tuple[str, int]:
    try:
        from pypdf import PdfReader
        from io import BytesIO

        reader = PdfReader(BytesIO(data))

        if reader.is_encrypted:
            raise HTTPException(
                status_code=400,
                detail="Password-protected PDFs are not supported.",
            )

        pages = []
        for page in reader.pages:
            pages.append(page.extract_text() or "")

        text = "\n".join(pages).strip()

        if not text:
            raise HTTPException(
                status_code=400,
                detail="No readable text found in this PDF.",
            )

        return text, len(reader.pages)

    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=400,
            detail="Unable to read this PDF file.",
        ) from exc


# --------------------------------------------------
# Ollama embeddings
# --------------------------------------------------

def generate_embeddings(texts: list[str]) -> list[list[float]]:
    url = settings.ollama_url.rstrip("/") + "/api/embed"
    all_embeddings = []

    try:
        with httpx.Client(
            timeout=settings.ollama_timeout_seconds
        ) as client:

            # Send small batches to avoid oversized requests.
            for start in range(0, len(texts), 16):
                batch = texts[start:start + 16]

                response = client.post(
                    url,
                    json={
                        "model": settings.ollama_embedding_model,
                        "input": batch,
                    },
                )
                response.raise_for_status()

                data = response.json()
                embeddings = data.get("embeddings")

                if not isinstance(embeddings, list):
                    raise ValueError("Missing embeddings in Ollama response.")

                if len(embeddings) != len(batch):
                    raise ValueError("Embedding count does not match input count.")

                for embedding in embeddings:
                    if (
                        not isinstance(embedding, list)
                        or len(embedding) != settings.embedding_dimensions
                    ):
                        raise ValueError("Unexpected embedding dimensions.")

                all_embeddings.extend(embeddings)

    except (httpx.HTTPError, ValueError, KeyError) as exc:
        raise HTTPException(
            status_code=502,
            detail="Embedding service unavailable or returned invalid data.",
        ) from exc

    return all_embeddings


# --------------------------------------------------
# Upload PDF
# --------------------------------------------------

@router.post("/upload")
async def upload_document(
    file: UploadFile = File(...),
    user: User = Depends(verified_user),
    db: Session = Depends(get_db),
):
    filename = (file.filename or "document.pdf").replace("\\", "/").split("/")[-1]

    if not filename.lower().endswith(".pdf"):
        raise HTTPException(400, "Only PDF files are supported.")

    data = await file.read(settings.knowledge_max_file_bytes + 1)

    if not data:
        raise HTTPException(400, "The uploaded file is empty.")

    if len(data) > settings.knowledge_max_file_bytes:
        raise HTTPException(413, "PDF exceeds the 10 MB upload limit.")

    if not data.startswith(b"%PDF-"):
        raise HTTPException(400, "Invalid PDF file.")

    text, page_count = extract_pdf(data)
    chunks = split_text(text)

    if not chunks:
        raise HTTPException(400, "No text chunks could be generated.")

    # Generate embeddings before writing to the database.
    embeddings = generate_embeddings(chunks)

    document = KnowledgeDocument(
        user_id=user.id,
        filename=filename[:255],
        file_hash=hashlib.sha256(data).hexdigest(),
        page_count=page_count,
        chunk_count=len(chunks),
    )

    try:
        db.add(document)
        db.flush()

        for index, (content, embedding) in enumerate(
            zip(chunks, embeddings)
        ):
            db.add(
                KnowledgeChunk(
                    document_id=document.id,
                    user_id=user.id,
                    chunk_index=index,
                    content=content,
                    embedding=json.dumps(embedding),
                )
            )

        db.commit()
        db.refresh(document)

    except Exception:
        db.rollback()
        raise HTTPException(500, "Unable to save the document.")

    return {
        "ok": True,
        "document_id": document.id,
        "filename": document.filename,
        "pages": document.page_count,
        "chunks": document.chunk_count,
        "embedding_dimensions": settings.embedding_dimensions,
    }


# --------------------------------------------------
# List current user's documents
# --------------------------------------------------

@router.get("/documents")
def list_documents(
    user: User = Depends(verified_user),
    db: Session = Depends(get_db),
):
    documents = db.scalars(
        select(KnowledgeDocument)
        .where(KnowledgeDocument.user_id == user.id)
        .order_by(KnowledgeDocument.created_at.desc())
    ).all()

    return {
        "documents": [
            {
                "id": doc.id,
                "filename": doc.filename,
                "pages": doc.page_count,
                "chunks": doc.chunk_count,
                "created_at": doc.created_at.isoformat(),
            }
            for doc in documents
        ]
    }


# --------------------------------------------------
# Semantic search
# --------------------------------------------------

class KnowledgeSearchRequest(BaseModel):
    question: str


def cosine_similarity(vector_a, vector_b) -> float:
    a = np.asarray(vector_a, dtype=np.float32)
    b = np.asarray(vector_b, dtype=np.float32)

    if a.shape != b.shape:
        raise ValueError("Embedding dimensions do not match.")

    norm_a = np.linalg.norm(a)
    norm_b = np.linalg.norm(b)

    if norm_a == 0 or norm_b == 0:
        return 0.0

    return float(np.dot(a, b) / (norm_a * norm_b))


def search_documents(
    question: str,
    user_id: int,
    db: Session,
    top_k: int = 3,
):
    question = question.strip()

    if not question:
        raise HTTPException(400, "Question cannot be empty.")

    # Generate embedding for the user's question.
    question_embedding = generate_embeddings([question])[0]

    # IMPORTANT: Restrict retrieval to this user's documents.
    rows = db.execute(
        select(KnowledgeChunk, KnowledgeDocument.filename)
        .join(
            KnowledgeDocument,
            KnowledgeChunk.document_id == KnowledgeDocument.id,
        )
        .where(
            KnowledgeChunk.user_id == user_id,
            KnowledgeDocument.user_id == user_id,
        )
    ).all()

    results = []

    for chunk, filename in rows:
        try:
            stored_embedding = json.loads(chunk.embedding)

            score = cosine_similarity(
                question_embedding,
                stored_embedding,
            )

        except (ValueError, TypeError, json.JSONDecodeError):
            continue

        results.append({
            "document_id": chunk.document_id,
            "filename": filename,
            "chunk_index": chunk.chunk_index,
            "content": chunk.content,
            "similarity": score,
        })

    results.sort(
        key=lambda item: item["similarity"],
        reverse=True,
    )

    return results[:top_k]


# --------------------------------------------------
# Search API
# --------------------------------------------------

@router.post("/search")
def search_knowledge(
    body: KnowledgeSearchRequest,
    user: User = Depends(verified_user),
    db: Session = Depends(get_db),
):
    results = search_documents(
        question=body.question,
        user_id=user.id,
        db=db,
        top_k=3,
    )

    return {
        "ok": True,
        "question": body.question,
        "result_count": len(results),
        "results": results,
    }
