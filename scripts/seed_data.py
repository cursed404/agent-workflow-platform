import json
from datetime import datetime
from pathlib import Path

from app.application.bootstrap import build_runtime


def main() -> None:
    runtime = build_runtime()
    seed_path = Path(__file__).resolve().parent.parent / "seed" / "documents.json"
    documents = json.loads(seed_path.read_text())
    created_by_key: dict[str, str] = {}

    for item in documents:
        previous_document_id = None
        previous_document_key = item.pop("previous_document_key", None)
        if previous_document_key is not None:
            previous_document_id = created_by_key.get(previous_document_key)

        document = runtime.document_service.create_document(
            key=item["key"],
            title=item["title"],
            source=item["source"],
            category=item["category"],
            version=item["version"],
            body=item["body"],
            tags=item["tags"],
            attributes=item["attributes"],
            published_at=datetime.fromisoformat(item["published_at"].replace("Z", "+00:00")),
            previous_document_id=previous_document_id,
        )
        created_by_key[item["key"]] = document.id

    runtime.tool_service.sync_catalog()
    print(f"Seeded {len(documents)} documents and synced tool definitions.")


if __name__ == "__main__":
    main()
