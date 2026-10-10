"""v9：日记录上的旧字段 → `plan`（P9 spec §5）。"""

from copy import deepcopy
from datetime import date

from app.legacy_schedule import build_forward_schedule as legacy_build
from app.schedule import build_schedule
from tests.test_schedule import base_store


def test_the_frozen_engine_matches_todays_engine_on_a_plain_store():
    store = base_store()
    assert legacy_build(deepcopy(store)) == build_schedule(deepcopy(store))

