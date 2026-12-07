import json

import httpx
import pytest

from app.services.manuscript_model import (
    ManuscriptModelClient,
    ManuscriptModelError,
)
from app.schemas.manuscript_pipeline import (
    ClassificationInput,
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
