# Debiasing and N-of-1 checklists

Verification legend for this file:
- **[existence-verified]**: PMID resolved in PubMed with a matching title or topic, 2026-12-07.
- **[method]**: a procedural rule of this project, not an evidence claim.

## 1. Five-tier anomaly triage (fill in every line)
| Tier | Question | Evidence to check (validator output / project scripts) | Result |
|---|---|---|---|
| 1 Technical | Could the API, sensor, PPG or ectopy explain it? | `bedtime_edit_days`, `ppg.low_validity_nights`, `changepoints`, the `pattern` HRV↑/HR↑ spike, unsynced days, `non_wear_time` | cleared / flagged / unmeasurable |
| 2 Systemic | Illness, immune or thermal load? | `temperature_deviation` ≥ +0.5 °C, lowest HR z > +0.5, HRV z < −0.5, rest mode, vaccine or illness tags | |
| 3 Circadian/behavioural/pharmacological | Drift in timing, load or drugs? | `jetlag_masks`, `social_jetlag`, `load_delta`, alcohol / late meal / late caffeine tags, medication timing and adherence (SUBJECT_ACTIVE §3) | |
| 4 Positional/mechanical | Airway variance that isn't the treatment? | supine (unmeasured), MAD step adaptation nights 1–7, `MAD partial`, `Congestion`, vagal saturation (HRV↓ + HR↓) | |
| 5 Novel signal | Is anything left after 1–4? | → **biomedical-evidence-verifier** before any mechanism is named | |

## 2. Six-domain confounder matrix
| Domain | Measured by | Control |
|---|---|---|
| Regime and washout leakage | regime windows (SUBJECT_ACTIVE §2), `is_step_confounded` | exclude from baselines; report separately |
| Medication and allergy | medication tags per SUBJECT_ACTIVE §3 tag coverage | stability check; untagged medications stay an unmeasured residual |
| Day of week | `weekend` | covariate in `mad_trial.py` §3c |
| Timing and duration | time in bed (effect size from `explore_findings.py`) | covariate; read efficiency alongside |
| Prior-day strain | `kcal100_tminus1` (effect size from `explore_findings.py`), `load_delta` | covariate |
| Position and mechanics | none (see SUBJECT_ACTIVE §3 for positional limits) | unmeasured residual; ask the user to tag supine nights if possible |

Also check algorithm and hardware changes, and illness (temperature, rest mode).

## 3. Cognitive debiasing (Croskerry-style forcing functions)
| Bias | What it looks like here | Counter |
|---|---|---|
| Anchoring | "Airway" stays primary after discordant data | Dual baselines; re-rank hypotheses after each new signal and write down what moved |
| Premature closure | Stopping at one plausible cause | Keep ≥3 hypotheses from different systems until a test separates them |
| Confirmation | Citing only nights or papers that fit | Consider the opposite: compute the strongest disconfirming metric; pair every literature query with a negative-outcome query |
| Base-rate neglect | A striking device flag treated as likely true | Use a sourced prior; natural frequencies (`bayesian_updater.py`) |
| Availability | One vivid night or paper over-weighted | Look at the full distribution or the systematic review |
| Search satisficing | Stopping once one finding fits | Finish this checklist; look for a second abnormality |
| Artifact blindness | Leak, clock offset, non-wear or PPG ectopy read as physiology | Triage tier 1 first |
| Correlated-evidence double counting | Multiplying several Oura-derived findings | Same device → same `--groups` value; report the conservative posterior |
| Regime leakage | Pooling across APAP, travel or washout | Segment first (SUBJECT_ACTIVE §2) |

**Diagnostic time-out** (write the answers):
1. What single finding contradicts hypothesis 1?
2. Could leak, a clock or DST offset, non-wear, PPG ectopy, an adaptation or washout window, or a medication change explain the whole pattern?
3. If hypothesis 1 is wrong at the clinic, what's next, and which test separates the two?
4. What non-airway cause fits these same nights?

The adversarial-role figure (top-2 accuracy 0/80 → 61/80) is [REF:jmir2024_bias]. Its numbers come from the user-supplied doc and have not been checked against the abstract: do not quote the number.

## 4. N-of-1 causal controls (CENT 2015 / Daza 2018) [existence-verified: PMID 25976398, 29621835]
- **Pre-specify** the outcome order (SUBJECT_ACTIVE §4), the steady-state definition and the analysis before looking at the nights [method].
- **Power gate** [method, references/analysis-protocol.md §5]: n < 7 anecdotal; 7–13 exploratory; ≥ 14 confounder-adjusted.
- **Autocorrelation:** report ACF(1) for each outcome. When |ACF(1)| > 0.2, use HAC errors, detrending or a block permutation, never a naïve t-test.
- **Run-in and washout:** exclude nights 1–7 after each MAD step and the post-travel washout from steady-state tests. Report them in a separate table.
- **Confounding by indication:** for PRN tags (antihistamines, congestion, edibles), compare the t−1 and t−2 nights before the tag with the other nights. If they already differ, the tag marks a state, not a cause.
- **Carry-over:** MAD effects and jaw adaptation can persist after a step back. An ABAB design needs washout blocks ≥ the adaptation gate.
- **ABAB proposal** (only when a signal crosses ±0.5 SD across ≥14 clean nights): blocks of ≥7 nights at the chosen setting versus 0 mm, ideally with the order randomized, with identical tagging. It's a question for the user and their treating clinician, not an instruction.

## 5. Green / Amber / Red thresholds
| Level | Criteria |
|---|---|
| Green | Variation inside LoA / ±1.0 SD; single nights |
| Amber | A 3–7-day transient; a febrile spike; a jet-lag mask; titration nights 1–7; a medication shift |
| Red | ≥14–21 days of unconfounded strain (`lnRMSSD_7d` below −0.5 to −1.0 SD, CV%↑, lowest HR↑); persistent SpO2 < 95% or frequent breathing disturbances over 2–3 weeks; ESS ≥ 10, unrefreshing sleep or morning headache whatever the scores say; dream enactment on a serotonergic antidepressant; recurring ectopy-pattern spikes; a titration step complete or worsening |

Red → `assets/clinician-brief-template.md`. Any red-flag trigger (`red_flag_escalation.md`) overrides this table and opens the response.
