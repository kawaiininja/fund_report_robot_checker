from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.request_context import get_request_id
from app.core.trace_middleware import RequestIdMiddleware

app = FastAPI()
app.add_middleware(RequestIdMiddleware)


@app.get("/_echo_rid")
def echo():
    return {"rid": get_request_id()}


def test_generates_and_echoes_request_id():
    c = TestClient(app)
    r = c.get("/_echo_rid")
    assert r.status_code == 200
    assert r.headers.get("X-Request-ID")
    assert r.json()["rid"] == r.headers["X-Request-ID"]


def test_respects_incoming_request_id():
    c = TestClient(app)
    r = c.get("/_echo_rid", headers={"X-Request-ID": "abc-fixed-id"})
    assert r.headers["X-Request-ID"] == "abc-fixed-id"
    assert r.json()["rid"] == "abc-fixed-id"
