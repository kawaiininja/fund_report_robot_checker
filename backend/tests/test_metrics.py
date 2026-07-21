from app.core.metrics import inc, render_prometheus, set_gauge


def test_render_prometheus_includes_counter():
    inc("test_counter_total", {"env": "test"})
    body = render_prometheus()
    assert 'test_counter_total{env="test"} 1' in body


def test_render_prometheus_includes_gauge():
    set_gauge("test_gauge", 2.0)
    body = render_prometheus()
    assert "test_gauge 2.0" in body


def test_metrics_endpoint_exposes_prometheus_text(client):
    client.get("/api/health")
    r = client.get("/api/metrics")
    assert r.status_code == 200
    assert "http_requests_total" in r.text
    assert "llm_circuit_state" in r.text


def test_metrics_endpoint_requires_admin(unauthenticated_client):
    r = unauthenticated_client.get("/api/metrics")
    assert r.status_code == 401
