import pytest

from src import eval_model


def test_warmup_rejects_unavailable_server(monkeypatch):
    def unavailable(*args):
        raise RuntimeError("Inference stream failed")

    monkeypatch.setattr(eval_model, "evaluate", unavailable)
    with pytest.raises(RuntimeError, match="Warm-up failed for ft_q8"):
        eval_model.warmup(None, {}, "ft_q8")


def test_warmup_rejects_empty_stream(monkeypatch):
    monkeypatch.setattr(eval_model, "evaluate", lambda *args: {"output": "  "})
    with pytest.raises(RuntimeError, match="Empty model response"):
        eval_model.warmup(None, {}, "ft_fp16")


def test_warmup_does_not_score_output(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(eval_model, "evaluate", lambda *args: {"output": "{}", "schema_valid": 0})
    eval_model.warmup(None, {}, "ft_q8")
    assert not (tmp_path / "reports").exists()
