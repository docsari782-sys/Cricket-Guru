from app.main import _telegram_match_tokens, _telegram_provider_source


def test_bengali_and_english_match_titles_normalize_to_same_teams():
    assert _telegram_match_tokens("বাংলাদেশ বনাম ভারত") == {"bangladesh", "india"}
    assert _telegram_match_tokens("Bangladesh vs India") == {"bangladesh", "india"}


def test_match_tokens_ignore_case_and_common_vs_separators():
    assert _telegram_match_tokens("INDIA V BANGLADESH") == {"india", "bangladesh"}


def test_provider_label_and_source_id_are_derived_from_url():
    source = _telegram_provider_source(
        "https://www.example-stream.test/live/abc", "match-1", 0, "live"
    )
    assert source["label"] == "example-stream.test"
    assert source["source_id"].startswith("tg_")
    assert source["match_id"] == "match-1"
    assert source["source_type"] == "live"
    assert source["priority"] == 100
