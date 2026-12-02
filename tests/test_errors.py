import json

from goway_lib.errors import Conflict, NotFound, or_404, problem_responses


def test_problem_shape():
    problem = Conflict("Balance too low", key="wallet.below_floor", params={"minimum": 200000})
    body = problem.to_dict(instance="/v1/offers/x/accept", trace_id="abc")
    assert body["status"] == 409
    assert body["code"] == "CONFLICT"
    assert body["type"].endswith("/conflict")
    assert body["key"] == "wallet.below_floor"
    assert body["params"] == {"minimum": 200000}
    assert body["instance"] == "/v1/offers/x/accept"
    assert body["trace_id"] == "abc"


def test_or_404():
    assert or_404("value", "order") == "value"
    try:
        or_404(None, "order")
        raise AssertionError("should have raised")
    except NotFound as exc:
        assert exc.params == {"resource": "order"}


def test_problem_responses_openapi():
    responses = problem_responses(400, 404)
    assert set(responses) == {400, 404}
    assert "application/problem+json" in responses[404]["content"]


def test_every_published_subject_is_stream_covered():
    from goway_lib.events.publisher import DEFAULT_SUBJECTS

    published = [
        "order.created",
        "offer.accepted",
        "wallet.balance_changed",
        "driver.presence_changed",
        "user.created",
        "user.updated",
        "user.session_revoked",
        "device.upserted",
        "vehicle.upserted",
        "carrier.verification_changed",
        "region.updated",
        "load.posted",
        "booking.created",
        "membership.created",
        "membership.removed",
    ]
    prefixes = tuple(s[:-1] for s in DEFAULT_SUBJECTS if s.endswith(">"))
    uncovered = [s for s in published if not s.startswith(prefixes)]
    assert uncovered == []


def test_validation_errors_documented_as_problems():
    from fastapi import FastAPI
    from pydantic import BaseModel

    from goway_lib.handlers import install_handlers

    class Body(BaseModel):
        name: str

    app = FastAPI()
    install_handlers(app)

    @app.post("/things")
    async def create(body: Body) -> Body:
        return body

    schema = app.openapi()
    assert set(schema["paths"]["/things"]["post"]["responses"]["422"]["content"]) == {"application/problem+json"}
    assert "HTTPValidationError" not in schema["components"]["schemas"]
    assert app.openapi() is schema


def test_webhooks_callbacks_and_a_model_called_validation_error_survive_the_rewrite():
    from fastapi import APIRouter, FastAPI
    from pydantic import BaseModel

    from goway_lib.handlers import install_handlers

    class ValidationError(BaseModel):
        rule: str

    class Body(BaseModel):
        name: str
        check: ValidationError | None = None

    app = FastAPI()
    install_handlers(app)
    hooks = APIRouter()

    @hooks.post("{$callback_url}/done")
    def done(body: Body) -> None: ...

    @app.webhooks.post("load-booked")
    def booked(body: Body) -> None: ...

    @app.post("/things", callbacks=hooks.routes)
    async def create(body: Body) -> Body:
        return body

    schema = app.openapi()
    text = json.dumps(schema)
    assert "HTTPValidationError" not in text
    assert "ValidationError" in schema["components"]["schemas"]
    assert set(schema["webhooks"]["load-booked"]["post"]["responses"]["422"]["content"]) == {"application/problem+json"}


def test_server_side_problems_are_logged_with_their_cause(caplog):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from goway_lib.errors import UpstreamUnavailable
    from goway_lib.handlers import install_handlers

    app = FastAPI()
    install_handlers(app)

    @app.get("/down")
    async def down():
        try:
            raise ConnectionResetError("peer closed")
        except ConnectionResetError as exc:
            raise UpstreamUnavailable("Auth Service is unreachable") from exc

    @app.get("/missing")
    async def missing():
        raise NotFound("no such load", params={"resource": "load"})

    client = TestClient(app)
    with caplog.at_level("ERROR", logger="goway_lib.handlers"):
        assert client.get("/missing").status_code == 404
        assert caplog.records == []
        assert client.get("/down").status_code == 502
    [record] = caplog.records
    assert "UPSTREAM_UNAVAILABLE on GET /down" in record.getMessage()
    assert isinstance(record.exc_info[1].__cause__, ConnectionResetError)
