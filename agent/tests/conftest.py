import httpx
import pytest


@pytest.fixture(autouse=True)
def offline_tests(monkeypatch):
    # Provider contract tests replace individual transports with controlled responses.
    def refuse(*args, **kwargs):
        pytest.fail("Unexpected outbound HTTP request in unit tests")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", refuse)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", refuse)
    for key in (
        "LOCAL_DEMO",
        "PAID_API_KEY",
        "PAID_MODEL",
        "RAZORPAY_KEY_ID",
        "RAZORPAY_KEY_SECRET",
        "SERPER_API_KEY",
        "INTEROP_SECRET",
    ):
        monkeypatch.delenv(key, raising=False)
