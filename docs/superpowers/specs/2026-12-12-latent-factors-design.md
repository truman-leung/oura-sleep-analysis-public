# Frozen latent factors for the MAD trial: design

## Intent
About 25 overlapping nightly Oura metrics are tested one by one against the trial baselines. Many of them move together, so chance findings multiply. The aim is to summarize them as a few latent patterns plus fixed domain scores, then test whether the MAD moves those. "Is the MAD moving anything" is the primary use. Secondary uses: which patterns bad nights share, and links to Groggy and Energy from 14 rated days.

## Approaches
- **A (chosen): exploratory factor analysis, fitted on pre-device nights and frozen.** Principal-axis factoring with oblimin rotation. The number of factors comes from parallel analysis. A factor is used only if it is stable under split-half and bootstrap refits.
- **B: PCA components.** Rejected: hard to name, and the first component tends to measure night length.
- **C (kept as a cross-check): fixed domain composites.** Each composite is the mean of sign-aligned z-scores within a hand-picked domain. A device effect is credible only if it shows in both A and C.

## Constraints
- **Freeze before results.** Fit only on nights before `trial_start` that aren't excluded, temperature outliers, APAP, DISE, travel, post-travel washout or rest mode. Freeze before the first steady-state night at the final setting.
  - The frozen file is personal-derived data. It lives in `reports/factors/frozen.json` (gitignored).
  - Refitting needs `--refit` and is reported.
- **Same comparison as the other trial metrics.** Scores go through `mad_trial.adjusted_deviation` (time in bed, prior-day kcal, weekend) against the clean pre-travel baseline. Once ≥ 14 steady nights exist, `treatment_model` runs on them. The power labels are the trial's.
- **Orientation.** Every score is oriented so that higher means worse, using a per-variable "worse" sign. Units are SDs of the fit set.
- **Missing values.** A night missing a variable is scored with that variable at its fit mean, and the missing count is reported.
- **Descriptive only.** This is Tier 1. Factor names are labels from the top loadings, not constructs. Nothing in this design is an efficacy claim before the power gate passes.
- **No personal data in git.** Tests use synthetic 2020 data.

## Stability rule
- For each factor, compute Tucker congruence against the full fit, with factors matched by the Hungarian method:
  - split-half (odd vs even nights)
  - median of 50 bootstrap refits
- A factor is stable if both values are ≥ 0.85.
- Unstable factors are still reported but marked. The check-in then leads with the domain composites.

## Output
- **CLI `scripts/latent_factors.py`:**
  - `--fit` / `--refit` to fit and freeze
  - by default, prints the loadings summary, stability, the trial view, the last 10 nights' scores and the symptom link (from 14 rated days)
  - `--json` for the full payload
- **Check-in:** one `latent` line with the median adjusted z per factor and per domain on the current step, with `n`. `COMPACT_MAX_BYTES` rises to 2400 to make room.

## Left to the builder
The exact variable list and signs (in the script, with a comment per variable), the bootstrap seed and the number of parallel-analysis draws.
