import hashlib
import math
import re
from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.infrastructure.models import DocumentModel

TOKEN_PATTERN = re.compile(r"[a-zа-яё0-9]{2,}")
STOPWORDS = {
    "a",
    "an",
    "and",
    "answer",
    "article",
    "collect",
    "compare",
    "compliance",
    "concise",
    "context",
    "create",
    "differences",
    "document",
    "documents",
    "draft",
    "find",
    "from",
    "gather",
    "if",
    "internal",
    "is",
    "latest",
    "missing",
    "open",
    "previous",
    "produce",
    "request",
    "review",
    "summarize",
    "the",
    "with",
    "без",
    "быть",
    "все",
    "внутренние",
    "где",
    "дай",
    "для",
    "документ",
    "документы",
    "если",
    "есть",
    "или",
    "как",
    "контекст",
    "кратко",
    "который",
    "на",
    "нужной",
    "нужно",
    "ответ",
    "от",
    "политики",
    "политику",
    "по",
    "последней",
    "предыдущей",
    "при",
    "про",
    "собери",
    "создай",
    "статья",
    "статьи",
    "цитатами",
    "это",
}


def tokenize(text: str) -> list[str]:
    return [token for token in TOKEN_PATTERN.findall(text.lower()) if token not in STOPWORDS]


def embed_text(text: str, dimensions: int = 32) -> list[float]:
    # Это простой локальный заменитель эмбеддингов: хэшируем слова в короткий вектор.
    vector = [0.0] * dimensions
    for token in tokenize(text):
        digest = hashlib.sha256(token.encode("utf-8")).digest()
        index = digest[0] % dimensions
        sign = 1.0 if digest[1] % 2 == 0 else -1.0
        vector[index] += sign
    norm = math.sqrt(sum(component * component for component in vector)) or 1.0
    return [component / norm for component in vector]


def cosine_similarity(left: Iterable[float], right: Iterable[float]) -> float:
    left_list = list(left)
    right_list = list(right)
    return sum(left_value * right_value for left_value, right_value in zip(left_list, right_list, strict=False))


def excerpt(body: str, limit: int = 220) -> str:
    normalized = " ".join(body.split())
    return normalized[:limit] + ("..." if len(normalized) > limit else "")


@dataclass(slots=True)
class SearchHit:
    document: DocumentModel
    score: float
    keyword_overlap: int
    excerpt: str


class KnowledgeRetriever:
    def embed(self, text: str) -> list[float]:
        return embed_text(text)

    def search(self, session: Session, query: str, limit: int = 5) -> list[SearchHit]:
        query_vector = self.embed(query)
        query_tokens = set(tokenize(query))
        documents = list(session.scalars(select(DocumentModel).order_by(DocumentModel.published_at.desc())))
        hits: list[SearchHit] = []
        for document in documents:
            document_vector = document.embedding or self.embed(f"{document.title} {document.body}")
            keyword_overlap = len(query_tokens.intersection(tokenize(f"{document.title} {document.body}")))
            # Чуть поднимаем score за совпадение слов, чтобы локальный поиск вел себя понятнее.
            score = cosine_similarity(query_vector, document_vector) + (keyword_overlap * 0.05)
            hits.append(
                SearchHit(
                    document=document,
                    score=score,
                    keyword_overlap=keyword_overlap,
                    excerpt=excerpt(document.body),
                )
            )
        hits.sort(key=lambda item: item.score, reverse=True)
        return hits[:limit]

    def find_latest_by_title(self, session: Session, query: str) -> DocumentModel | None:
        hits = self.search(session=session, query=query, limit=5)
        if not hits:
            return None
        # Из найденного берем самый новый документ, чтобы попасть в актуальную версию.
        return max(hits, key=lambda item: item.document.published_at).document
