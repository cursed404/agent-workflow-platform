from fastapi import APIRouter, Depends, status

from app.api.dependencies import get_runtime
from app.api.schemas import DocumentCreateRequest, DocumentResponse
from app.application.bootstrap import ApplicationRuntime

router = APIRouter(prefix="/api/v1/documents", tags=["documents"])


@router.post("", response_model=DocumentResponse, status_code=status.HTTP_201_CREATED)
def create_document(
    payload: DocumentCreateRequest,
    runtime: ApplicationRuntime = Depends(get_runtime),
) -> DocumentResponse:
    document = runtime.document_service.create_document(
        key=payload.key,
        title=payload.title,
        source=payload.source,
        category=payload.category,
        version=payload.version,
        body=payload.body,
        tags=payload.tags,
        attributes=payload.attributes,
        published_at=payload.published_at,
        previous_document_id=payload.previous_document_id,
    )
    return DocumentResponse.model_validate(document)


@router.get("", response_model=list[DocumentResponse])
def list_documents(runtime: ApplicationRuntime = Depends(get_runtime)) -> list[DocumentResponse]:
    documents = runtime.document_service.list_documents()
    return [DocumentResponse.model_validate(document) for document in documents]

