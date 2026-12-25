import json
import math

import pytest

from skillpaths import add

add("sleep-phenotype-clinician")
import bayesian_updater as bu  # noqa: E402


def test_mixed_group_keeps_the_disconfirming_finding():
    """The SKILL.md example: a correlated pair that disagrees must not drop the disconfirming half."""
    r = bu.update(0.15, [2.4, 0.5], ["wake down", "surge flat"], ["oura", "oura"])
    assert {k["dlr"] for k in r["kept_per_group"]} == {2.4, 0.5}
    assert r["posterior_conservative"] == r["posterior_independent"]
    assert any("opposing" in w for w in r["warnings"])


@pytest.mark.parametrize("dlrs", [[2.4, 0.5], [4, 3, 0.5], [4, 0.5, 0.5], [4, 0.5, 0.5, 0.5], [0.2, 0.3, 2], [3, 2]])
@pytest.mark.parametrize("prior", [0.1, 0.5, 0.9])
def test_one_group_is_never_further_from_the_prior_than_independent(prior, dlrs):
    r = bu.update(prior, dlrs, groups=["oura"] * len(dlrs))
    assert abs(r["posterior_conservative"] - prior) <= abs(r["posterior_independent"] - prior) + 1e-4


def test_extreme_ratios_do_not_overflow():
    up, down = bu.update(0.5, [1e200] * 3), bu.update(0.5, [1e-200] * 3)
    for r, want in ((up, 1.0), (down, 0.0)):
        assert math.isfinite(r["posterior_independent"]) and r["posterior_independent"] == want
        assert all(math.isfinite(s["posterior"]) for s in r["steps"])


def test_cli_strips_spaces_around_groups_and_labels(capsys):
    assert bu.main(["--prior", "0.1", "--dlrs", "3,2", "--labels", "one, two", "--groups", "a, a"]) == 0
    r = json.loads(capsys.readouterr().out)
    assert [s["finding"] for s in r["steps"]] == ["one", "two"]
    assert [k["dlr"] for k in r["kept_per_group"]] == [3.0] and "group 'a' has 2 findings (one, two)" in r["warnings"][0]


@pytest.mark.parametrize("bad", [0, -5, float("nan")])
def test_denominator_must_be_positive(bad):
    with pytest.raises(ValueError, match="denominator"):
        bu.update(0.1, [2], denominator=bad)


def test_cli_reports_a_bad_denominator_as_json(capsys):
    assert bu.main(["--prior", "0.1", "--dlrs", "2", "--denominator", "0"]) == 2
    assert "denominator" in json.loads(capsys.readouterr().out)["error"]


@pytest.mark.parametrize("dlrs, capped", [
    ([4, 0.5, 0.8], True),             # pair 2.0, all together 1.6
    ([4, 0.5, 0.5, 0.5], True),        # pair raises, all together lower: no shift
    ([4, 0.5, 0.5], True),             # everything cancels
    ([4, 0.5], False), ([4, 3, 0.5], False), ([2, 0.5], False), ([3, 2], False), ([0.2, 0.3], False), ([4, 1, 0.5], False)])
def test_warns_exactly_when_the_kept_findings_do_not_give_the_conservative_posterior(dlrs, capped):
    r = bu.update(0.3, dlrs, groups=["oura"] * len(dlrs))
    from_kept = bu._prob(bu._logit(0.3) + sum(math.log(k["dlr"]) for k in r["kept_per_group"]))
    assert (abs(from_kept - r["posterior_conservative"]) > 1e-3) == capped
    assert any("group 'oura'" in w and "capped" in w for w in r["warnings"]) == capped
