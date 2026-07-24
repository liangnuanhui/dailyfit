from app.keywords import extract_day_label, extract_keywords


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
