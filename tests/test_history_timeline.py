import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import history_timeline as HT  # noqa: E402


def test_changepoint_finds_single_step():
    rng = np.random.default_rng(0)
    idx = pd.date_range("2022-01-01", periods=200, freq="D")
    s = pd.Series(np.r_[rng.normal(57, 2, 120), rng.normal(63, 2, 80)], index=idx)
    cps = HT.changepoints(s, min_effect=2.0)
    assert len(cps) >= 1
    main = min(cps, key=lambda c: c["p"])
    assert abs((main["date"] - idx[120]).days) <= 5
    assert 4 < main["shift"] < 8


def test_no_changepoint_in_flat_noise_or_below_effect_floor():
    rng = np.random.default_rng(1)
    idx = pd.date_range("2022-01-01", periods=200, freq="D")
    assert HT.changepoints(pd.Series(rng.normal(60, 2, 200), index=idx), min_effect=2.0) == []
    small = pd.Series(np.r_[rng.normal(60, .3, 100), rng.normal(61, .3, 100)], index=idx)
    assert HT.changepoints(small, min_effect=2.0) == []


def test_render_embeds_data():
    html = HT.render({"panels": {}, "changepoints": [], "offsets": {}, "switches": [], "bands": [], "events": []})
    assert html.startswith("<!DOCTYPE html>") and "__DATA__" not in html


def test_render_escapes_script_close_and_guards_flat_scales():
    import json
    import re
    label = "</script><b>x"
    data = {"panels": {}, "changepoints": [], "offsets": {}, "switches": [], "bands": [],
            "events": [{"date": "2020-01-01", "label": label}]}
    html = HT.render(data)
    assert html.count("</script>") == 1
    assert json.loads(re.search(r"const D=(.*);\n", html).group(1)) == data
    assert "(hi-lo)*.08||1" in html and "((x1-x0)||1)" in html
