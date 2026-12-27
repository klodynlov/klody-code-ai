from unittest.mock import Mock

import config
import pytest
from agent import experts


@pytest.mark.parametrize("reason", ["ready", "gpu", "resident", "absent", "distant", "inflight"])
def test_warm_venus(monkeypatch, reason):
    base = "https://example.org/v1" if reason == "distant" else "http://127.0.0.1:8090/v1"
    monkeypatch.setattr(config, "LOCAL_EXPERTS", True)
    monkeypatch.setattr(config, "BACKEND", "mlx")
    monkeypatch.setattr(config, "LLM_BASE_URL", base)
    state = {"gpu_busy": reason == "gpu", "resident_gb": int(reason == "resident"),
             "workers": {} if reason == "absent" else {
                 "venus125": {"running": False, "inflight": int(reason == "inflight")}}}
    get, post = Mock(), Mock()
    get.return_value.json.return_value = state
    monkeypatch.setattr(experts.httpx, "get", get)
    monkeypatch.setattr(experts.httpx, "post", post)
    experts.warm_venus125()
    if reason == "ready":
        assert post.call_args.args == ("http://127.0.0.1:8090/admin/prepare-venus125",)
        assert post.call_args.kwargs["headers"]["X-Klody-Source"] == "system"
        assert not post.call_args.kwargs["trust_env"]
    else:
        post.assert_not_called()
    if reason == "distant":
        get.assert_not_called()
