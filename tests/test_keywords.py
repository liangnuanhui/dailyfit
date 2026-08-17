from unittest.mock import patch

from app.keywords import extract_day_label, extract_keywords, parse_keyword_payload, refine_keywords


def test_day_label():
    assert extract_day_label("DAY 8: 35 MIN HIIT") == 8
    assert extract_day_label("FORGE - Day 3") == 3


def test_keywords_strip_comeback_series():
    title = "Day 1: 30 MIN KILLER HIIT Workout - No Equipment (HIIT IT HARD - The Comeback)"
    kws = extract_keywords(title)
    assert "hiit" in kws
    assert "背" not in kws  # must not match comeback


def test_forge_lower_body():
    title = "40 Min TOASTY Lower Body Strength Workout with Weights | Build Muscle at Home | FORGE - Day 3"
    kws = extract_keywords(title)
    assert "下肢" in kws
    assert "力量" in kws or "负重" in kws


def test_hyrox_hiit():
    title = "1 Hour HARD HYROX HIIT Workout with Dumbbells Only | At Home Cardio Conditioning"
    kws = extract_keywords(title)
    assert "hyrox" in kws
    assert "hiit" in kws
    assert "负重" in kws
    assert "有氧" in kws


def test_parse_keyword_payload_keeps_freeform_tags():
    raw = '好的：["MetCon", "全身循环", "有氧"]'
    assert parse_keyword_payload(raw) == ["MetCon", "全身循环", "有氧"]


def test_refine_keywords_uses_rules_when_no_token():
    title = "10 Min Cardio Workout That Will BURN FAST At-Home Without Equipment"
    with patch.dict("os.environ", {"MODELSCOPE_TOKEN": ""}, clear=False):
        tags = refine_keywords(title)
    assert "有氧" in tags
    assert "燃脂" in tags


def test_refine_keywords_prefers_model_tags_when_api_ok():
    title = "Express Full Body MetCon: Strength and Cardio Circuits"
    fake = {
        "choices": [
            {
                    "message": {
                        "reasoning_content": "分析标题…",
                        "content": '["MetCon", "全身", "循环训练"]',
                    }
                }
        ]
    }
    with (
        patch.dict("os.environ", {"MODELSCOPE_TOKEN": "ms-test"}, clear=False),
        patch("app.keywords._modelscope_chat", return_value=fake),
    ):
        tags = refine_keywords(title)
    assert tags == ["MetCon", "全身", "循环训练"]


def test_refine_keywords_reads_reasoning_when_content_empty():
    title = "Express Full Body MetCon"
    fake = {
        "choices": [
            {
                "message": {
                    "reasoning_content": '["MetCon", "力量循环"]',
                    "content": "",
                }
            }
        ]
    }
    with (
        patch.dict("os.environ", {"MODELSCOPE_TOKEN": "ms-test"}, clear=False),
        patch("app.keywords._modelscope_chat", return_value=fake),
    ):
        assert refine_keywords(title) == ["MetCon", "力量循环"]


def test_refine_keywords_falls_back_when_api_fails():
    title = "45 Min NO REPEAT Lower Body Strength Workout with Weights"
    with (
        patch.dict("os.environ", {"MODELSCOPE_TOKEN": "ms-test"}, clear=False),
        patch("app.keywords._modelscope_chat", side_effect=OSError("timeout")),
    ):
        tags = refine_keywords(title)
    assert "下肢" in tags
    assert "力量" in tags or "负重" in tags
