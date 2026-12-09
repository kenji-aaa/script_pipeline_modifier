import costs
import llm


def test_retired_image_model_is_replaced(monkeypatch):
    monkeypatch.setattr(llm, "_conn_settings", lambda name: {"image_model": "gpt-image-1-mini"})
    assert llm.get_model("openai", "image") == "gpt-image-2.6-flare"


def test_current_image_model_kept(monkeypatch):
    monkeypatch.setattr(llm, "_conn_settings", lambda name: {"image_model": "gpt-image-2.6-sunburst"})
    assert llm.get_model("openai", "image") == "gpt-image-2.6-sunburst"


def test_default_and_list_have_no_retired():
    assert llm.IMAGE_MODELS["openai"][0] == "gpt-image-2.6-flare"
    assert not set(llm.IMAGE_MODELS["openai"]) & set(llm.RETIRED_IMAGE_MODELS)


def test_image_cost_from_usage():
    usd = costs.IMAGE_TOKEN_PRICES["gpt-image-2.6-flare"]
    assert usd == (5.00, 30.00)
    assert costs.image_estimate("gpt-image-2.6-flare") > 0.015
    assert costs.image_estimate("unknown-model") >= 0.05


def test_text_model_retired_mapped(monkeypatch):
    monkeypatch.setattr(llm, "_conn_settings", lambda name: {"model": "gpt-5-mini"})
    assert llm.get_model("openai") == "gpt-6.1-terra"
    assert "gpt-5-mini" not in llm.PRESETS["openai"]["models"]
