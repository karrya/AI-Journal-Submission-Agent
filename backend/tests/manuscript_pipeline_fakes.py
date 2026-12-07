"""Safe fake model used by manuscript generation integration tests."""

from app.schemas.manuscript_pipeline import MaterialDraftResult


class FakeDraftModel:
    def draft_material(self, payload):
        content = {}
        if payload.document_type.value == "COVER_LETTER":
            content = {"highlights": ["First finding", "Second finding", "Third finding"]}
        elif payload.document_type.value == "HIGHLIGHTS":
            content = {"items": ["First finding", "Second finding", "Third finding"]}
        elif payload.document_type.value == "GRAPHICAL_ABSTRACT":
            content = {
                "caption": "Synthetic pipeline",
                "blocks": [
                    {"kind": "flow", "text": "Collect", "position": 1},
                    {"kind": "flow", "text": "Fuse", "position": 2},
                    {"kind": "flow", "text": "Monitor", "position": 3},
                ],
            }
        return MaterialDraftResult(
            document_type=payload.document_type,
            content=content,
            source_anchors=["p1", "p1", "p1"],
        )
