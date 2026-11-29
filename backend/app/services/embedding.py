"""Small helpers shared by indexing (documents) and retrieval (queries) so both embed text the same way."""

from typing import Literal

# nomic-embed-text was trained with task prefixes; using them noticeably improves retrieval quality.
# They are added only when the text is embedded; the stored chunk text is never changed.
_PREFIXES = {
    "nomic": {"query": "search_query: ", "document": "search_document: "},
}


def prepare_text(model: str, text: str, kind: Literal["query", "document"]) -> str:
    for family, prefixes in _PREFIXES.items():
        if family in model.lower():
            return prefixes[kind] + text
    return text
