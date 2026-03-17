from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.application.retrieval import KnowledgeRetriever
from app.infrastructure.models import DocumentModel


class DocumentService:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        retriever: KnowledgeRetriever,
    ) -> None:
        self.session_factory = session_factory
        self.retriever = retriever

    def create_document(
        self,
        key: str,
        title: str,
        source: str,
        category: str,
        version: str,
        body: str,
        tags: list[str],
        attributes: dict[str, str],
        published_at: datetime,
        previous_document_id: str | None = None,
    ) -> DocumentModel:
        embedding = self.retriever.embed(f"{title}\n{body}")
        with self.session_factory() as session:
            existing = session.scalar(select(DocumentModel).where(DocumentModel.key == key))
            if existing is not None:
                existing.title = title
                existing.source = source
                existing.category = category
                existing.version = version
                existing.body = body
                existing.tags = tags
                existing.attributes = attributes
                existing.embedding = embedding
                existing.published_at = published_at
                existing.previous_document_id = previous_document_id
                session.commit()
                session.refresh(existing)
                return existing

            document = DocumentModel(
                key=key,
                title=title,
                source=source,
                category=category,
                version=version,
                body=body,
                tags=tags,
                attributes=attributes,
                embedding=embedding,
                published_at=published_at,
                previous_document_id=previous_document_id,
            )
            session.add(document)
            session.commit()
            session.refresh(document)
            return document

    def list_documents(self) -> list[DocumentModel]:
        with self.session_factory() as session:
            return list(session.scalars(select(DocumentModel).order_by(DocumentModel.published_at.desc())))

