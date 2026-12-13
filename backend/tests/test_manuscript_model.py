import json

import httpx
import pytest

from app.core.config import get_settings
from app.services.manuscript_model import (
    ManuscriptModelClient,
    ManuscriptModelError,
)
from app.schemas.manuscript_pipeline import (
    ClassificationInput,
    DocumentType,
    ImportItemKind,
    MaterialDraftInput,
    MetadataExtractionInput,
    ModelSection,
)


def response_for(content):
    return {"choices": [{"message": {"content": content}}]}


def classification_input(text="Synthetic manuscript"):
    return ClassificationInput(
        document_id="item-1", text=text, allowed_anchors=["p1"]
    )


def metadata_input(sections=None, max_chars=None):
    return MetadataExtractionInput(
        document_id="item-1",
        sections=sections or [ModelSection(heading="Title", text="Study", anchor="p1")],
        allowed_anchors=["p1", "p2"],
        allowed_fields=["title"],
    )


def client_for(handler, **kwargs):
    transport = httpx.MockTransport(handler)
    return ManuscriptModelClient(
        api_key="test-key",
        base_url="https://model.example/v1",
        model="test-model",
        http_client=httpx.Client(transport=transport),
        **kwargs,
    )


def test_model_uses_shared_kimi_temperature(monkeypatch):
    settings = get_settings().model_copy(update={"kimi_temperature": 1})
    monkeypatch.setattr("app.services.manuscript_model.get_settings", lambda: settings)
    requests = []

    def handler(request):
        requests.append(request)
        content = json.dumps({
            "item_id": "item-1",
            "kind": "MAIN_MANUSCRIPT",
            "confidence": 0.9,
            "source_anchor": "p1",
        })
        return httpx.Response(200, json=response_for(content))

    client_for(handler).classify(classification_input())

    assert json.loads(requests[0].content)["temperature"] == 1


def test_classification_request_lists_allowed_kind_values():
    requests = []

    def handler(request):
        requests.append(request)
        content = json.dumps({
            "item_id": "item-1",
            "kind": "MAIN_MANUSCRIPT",
            "confidence": 0.9,
            "source_anchor": "p1",
        })
        return httpx.Response(200, json=response_for(content))

    client_for(handler).classify(classification_input())

    system = json.loads(requests[0].content)["messages"][0]["content"]
    for kind in ImportItemKind:
        assert kind.value in system


def draft_content_for(document_type):
    if document_type == DocumentType.COVER_LETTER:
        return {"highlights": ["First finding", "Second finding", "Third finding"]}
    if document_type == DocumentType.AUTHOR_CONTRIBUTION:
        return {"assignments": [{"author_name": "Known Author", "roles": ["Methodology"]}]}
    if document_type == DocumentType.HIGHLIGHTS:
        return {"items": ["First finding", "Second finding", "Third finding"]}
    return {
        "caption": "Study overview",
        "blocks": [
            {"kind": "flow", "text": "Input", "position": 1},
            {"kind": "flow", "text": "Method", "position": 2},
            {"kind": "flow", "text": "Outcome", "position": 3},
        ],
    }


def draft_payload(document_type):
    return MaterialDraftInput(
        document_type=document_type,
        source_text="Synthetic manuscript",
        metadata={},
        allowed_anchors=["p1"],
    )


def draft_response(document_type, **overrides):
    return {
        "document_type": document_type.value,
        "content": draft_content_for(document_type),
        "source_anchors": ["p1"],
        **overrides,
    }


@pytest.mark.parametrize(
    ("document_type", "required_field"),
    [
        (DocumentType.COVER_LETTER, '"highlights"'),
        (DocumentType.AUTHOR_CONTRIBUTION, '"assignments"'),
        (DocumentType.HIGHLIGHTS, '"items"'),
        (DocumentType.GRAPHICAL_ABSTRACT, '"blocks"'),
    ],
)
def test_draft_request_requires_typed_content_object(document_type, required_field):
    requests = []

    def handler(request):
        requests.append(request)
        content = json.dumps(draft_response(document_type))
        return httpx.Response(200, json=response_for(content))

    payload = draft_payload(document_type)
    client_for(handler).draft_material(payload)

    system = json.loads(requests[0].content)["messages"][0]["content"]
    assert "one JSON object" in system
    assert "content must be a JSON object" in system
    assert required_field in system


def test_draft_input_limit_includes_anchored_sections():
    requests = []
    payload = draft_payload(DocumentType.HIGHLIGHTS)
    payload.source_text = "short"
    payload.sections = [ModelSection(heading="Results", text="x" * 100, anchor="p1")]

    def handler(request):
        requests.append(request)
        content = json.dumps(draft_response(DocumentType.HIGHLIGHTS))
        return httpx.Response(200, json=response_for(content))

    with pytest.raises(ManuscriptModelError) as error:
        client_for(handler, max_chars=20).draft_material(payload)

    assert error.value.code == "MODEL_INPUT_TOO_LARGE"
    assert requests == []


def test_draft_unwraps_single_item_response_array():
    response = [draft_response(DocumentType.COVER_LETTER)]
    client = client_for(
        lambda request: httpx.Response(200, json=response_for(json.dumps(response)))
    )

    result = client.draft_material(draft_payload(DocumentType.COVER_LETTER))

    assert result.document_type == DocumentType.COVER_LETTER


def test_draft_repairs_string_content_once():
    requests = []
    responses = [
        draft_response(DocumentType.COVER_LETTER, content=" prose instead of an object "),
        draft_response(DocumentType.COVER_LETTER),
    ]

    def handler(request):
        requests.append(request)
        content = json.dumps(responses[len(requests) - 1])
        return httpx.Response(200, json=response_for(content))

    result = client_for(handler).draft_material(draft_payload(DocumentType.COVER_LETTER))

    assert result.content == draft_content_for(DocumentType.COVER_LETTER)
    assert len(requests) == 2
    repair = json.loads(json.loads(requests[1].content)["messages"][1]["content"])
    assert "original_response" in repair
    assert repair["errors"]


def test_draft_repairs_invalid_source_anchor_once():
    requests = []
    responses = [
        draft_response(DocumentType.HIGHLIGHTS, source_anchors=["unknown"]),
        draft_response(DocumentType.HIGHLIGHTS),
    ]

    def handler(request):
        requests.append(request)
        content = json.dumps(responses[len(requests) - 1])
        return httpx.Response(200, json=response_for(content))

    result = client_for(handler).draft_material(draft_payload(DocumentType.HIGHLIGHTS))

    assert result.source_anchors == ["p1", "", ""]
    assert len(requests) == 2


def test_highlights_allow_blank_source_entries_without_repair():
    requests = []
    payload = draft_payload(DocumentType.HIGHLIGHTS)
    payload.allowed_anchors = ["p1", "p2"]

    def handler(request):
        requests.append(request)
        response = draft_response(DocumentType.HIGHLIGHTS, source_anchors=["p1", "", "p2"])
        return httpx.Response(200, json=response_for(json.dumps(response)))

    result = client_for(handler).draft_material(payload)

    assert result.source_anchors == ["p1", "", "p2"]
    assert len(requests) == 1
    system = json.loads(requests[0].content)["messages"][0]["content"]
    assert "empty string" in system
    assert "directly supports" in system


def test_highlights_pad_missing_sources_with_unlocated_entries():
    requests = []

    def handler(request):
        requests.append(request)
        response = draft_response(DocumentType.HIGHLIGHTS, source_anchors=[])
        return httpx.Response(200, json=response_for(json.dumps(response)))

    result = client_for(handler).draft_material(draft_payload(DocumentType.HIGHLIGHTS))

    assert result.source_anchors == ["", "", ""]
    assert len(requests) == 1


def test_draft_stops_after_one_failed_repair():
    requests = []

    def handler(request):
        requests.append(request)
        content = json.dumps(draft_response(DocumentType.HIGHLIGHTS, content={}))
        return httpx.Response(200, json=response_for(content))

    with pytest.raises(ManuscriptModelError) as error:
        client_for(handler).draft_material(draft_payload(DocumentType.HIGHLIGHTS))

    assert error.value.code == "MODEL_INVALID_RESPONSE"
    assert len(requests) == 2


def test_metadata_response_requires_valid_existing_anchors():
    invalid = {
        "candidates": [
            {
                "field_path": "title",
                "value": "Study",
                "source_anchor": "missing",
                "confidence": 0.9,
            }
        ]
    }
    client = client_for(lambda request: httpx.Response(200, json=response_for(json.dumps(invalid))))
    with pytest.raises(ManuscriptModelError) as error:
        client.extract_metadata(metadata_input())
    assert error.value.code == "MODEL_INVALID_RESPONSE"
    assert error.value.retryable is False


def test_model_request_redacts_credentials_again_before_send():
    requests = []

    def handler(request):
        requests.append(request)
        content = json.dumps(
            {
                "item_id": "item-1",
                "kind": "MAIN_MANUSCRIPT",
                "confidence": 0.9,
                "source_anchor": "p1",
            }
        )
        return httpx.Response(200, json=response_for(content))

    client = client_for(handler)
    result = client.classify(classification_input("密码：canary-password-981"))
    assert result.kind.value == "MAIN_MANUSCRIPT"
    assert b"canary-password-981" not in requests[0].content


def test_model_request_handles_unicode_and_generic_secret_variants():
    requests = []

    def handler(request):
        requests.append(request)
        content = json.dumps({
            "item_id": "item-1", "kind": "MAIN_MANUSCRIPT",
            "confidence": 0.9, "source_anchor": "p1",
        })
        return httpx.Response(200, json=response_for(content))

    client = client_for(handler)
    for text in (
        "API key＝canary-fullwidth",
        "token: canary-generic",
        "secret：canary-secret",
    ):
        client.classify(classification_input(text))
    serialized = b"".join(request.content for request in requests)
    assert b"canary-fullwidth" not in serialized
    assert b"canary-generic" not in serialized
    assert b"canary-secret" not in serialized


def test_code_fence_is_unwrapped_and_extra_fields_rejected():
    valid = {
        "item_id": "item-1",
        "kind": "MAIN_MANUSCRIPT",
        "confidence": 0.9,
        "source_anchor": "p1",
    }
    fenced = client_for(
        lambda request: httpx.Response(200, json=response_for(f"```json\n{json.dumps(valid)}\n```"))
    )
    assert fenced.classify(classification_input()).item_id == "item-1"

    invalid = dict(valid, unexpected=True)
    rejected = client_for(
        lambda request: httpx.Response(200, json=response_for(json.dumps(invalid)))
    )
    with pytest.raises(ManuscriptModelError) as error:
        rejected.classify(classification_input())
    assert error.value.code == "MODEL_INVALID_RESPONSE"


@pytest.mark.parametrize(
    ("status", "code", "retryable"),
    [
        (429, "MODEL_RATE_LIMIT", True),
        (500, "MODEL_SERVER_ERROR", True),
        (400, "MODEL_REQUEST_REJECTED", False),
        (401, "MODEL_AUTH_FAILED", False),
        (403, "MODEL_AUTH_FAILED", False),
    ],
)
def test_http_error_classification(status, code, retryable):
    client = client_for(lambda request: httpx.Response(status, json={"error": "safe"}))
    with pytest.raises(ManuscriptModelError) as error:
        client.classify(classification_input())
    assert error.value.code == code
    assert error.value.retryable is retryable


def test_connection_error_is_retryable():
    def handler(request):
        raise httpx.ConnectError("offline", request=request)

    client = client_for(handler)
    with pytest.raises(ManuscriptModelError) as error:
        client.classify(classification_input())
    assert error.value.code == "MODEL_UNAVAILABLE"
    assert error.value.retryable is True


def test_metadata_chunks_at_section_boundaries_without_truncating():
    sections = [
        ModelSection(heading="A", text="a" * 40, anchor="p1"),
        ModelSection(heading="B", text="b" * 40, anchor="p2"),
    ]
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json=response_for('{"candidates": []}'))

    client = client_for(handler, max_chars=60)
    result = client.extract_metadata(metadata_input(sections=sections))
    assert result.candidates == []
    assert len(calls) == 2
    for request in calls:
        payload = json.loads(request.content)
        content = json.loads(payload["messages"][1]["content"])
        assert sum(len(section["text"]) for section in content["sections"]) <= 60


def test_single_oversized_section_fails_without_calling_model():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(500)

    oversized = [ModelSection(heading="Huge", text="x" * 101, anchor="p1")]
    client = client_for(handler, max_chars=50)
    with pytest.raises(ManuscriptModelError) as error:
        client.extract_metadata(metadata_input(sections=oversized))
    assert error.value.code == "MODEL_INPUT_TOO_LARGE"
    assert error.value.retryable is False
    assert calls == []
