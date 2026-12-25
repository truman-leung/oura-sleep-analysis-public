# Airway phenotypes and therapies: evidence table

**Status** (checked 2026-12-07 with `pubmed_rtv.py`):
- **FT**: numbers found verbatim in the open full text.
- **AB**: numbers found verbatim in the abstract.
- **EX**: the PMID resolves and the topic matches; numbers not checked or not found.
- **UNV**: user-supplied, not verified. Never quote as fact; route to biomedical-evidence-verifier first.

Subject facts come from `SUBJECT_ACTIVE.md` §1 and the subject's DISE document. They aren't restated here.

## Diagnosis and scoring
| Topic | Source | Status | Use |
|---|---|---|---|
| PSG/HSAT over questionnaires or wearables for diagnosis; attended PSG for complex patients | Kapur et al., *JCSM* 2017, PMID 28162150 | EX | Wearables can't diagnose OSA or UARS |
| AASM v3 hypopnea rule (≥3% desaturation **or** arousal) vs the 4% rule; RERAs count only in RDI | `aasm_esrs_guidelines_2026.md` | as stated there | Check which rules the subject's PSGs used (SUBJECT_ACTIVE §1) |
| UARS / RERA in ICSD-3-TR | — | UNV | Retrieve before citing |
| CAP sleep instability rises with flow limitation (UARS) | Guilleminault et al. 2007, PMID 17552380 | EX | Mechanism for fragmentation without desaturation |
| PALM endotypes (Pcrit, arousal threshold, loop gain, muscle responsiveness) | Eckert et al., *AJRCCM* 2013, PMID 23721582 | EX | Endotype language only, unless the subject has formal endotyping |
| PTT / pulse-wave micro-arousals | — | UNV | Oura can't measure them |

## DISE and mandibular advancement (MAD)
| Topic | Source | Status | Use |
|---|---|---|---|
| Complete concentric palatal collapse and MAD outcome: 38% (worsening group), OR 5.32 | Op de Beeck et al. 2019, PMID 31482830 | AB for 38 and 5.32; **69% non-response UNV** (missing from the abstract; full text returned an error) | Supports "partial response expected"; quote only 38% and OR 5.32 until 69% is read |
| Secondary (tongue-base-driven) epiglottic collapse improves with a mandibular positioner at DISE | Fernández-Sanjuán et al. 2024, PMID 38592035 | EX | Compare with the subject's DISE jaw-thrust response |
| MAD effect on the epiglottis, OR 0.49 | Tukanov et al. 2025, PMID 41303178 | FT (0.49) | Read the excerpt for the direction before quoting |
| Epiglottic collapse: milder OSA, good response (to non-PAP therapy) | Kim et al. 2021, PMID 33094721 (PMC7927331) | EX | Title claim only; "PAP worsening" is **UNV** |
| Complete concentric collapse: treatment patterns, ESP conversion | Cole et al. 2025, PMID 39981797 | EX | Context for palate-surgery questions |
| DISE patterns and MMA outcome | Kastoer et al. 2020, PMID 31034634 | EX | Context for MMA questions |
| Van de Perck 2021 (AP-lateral-wall mimic of CCC) | — | UNV (no PMID) | Retrieve before citing |
| MAD dose–response: plateau around 6.5 mm; −2.6% … per mm | *Ann Am Thorac Soc* 2025, PMID 39965144 | AB (6.5, 2.6) | Read the excerpt for the outcome unit before quoting "−2.6% TST/mm" |
| MAD at 0 mm protrusion and vertical opening | Durán-Cantolla et al. 2015, PMID 26241460 (PMC4598931) | EX | The "0 mm vertical-opening worsening" claim is **UNV**. Phrase it as a hypothesis for the 0 mm nights. |
| Nasal resistance predicts oral-appliance outcome | Zeng et al., *Sleep* 2008, PMID 18457242 | EX | Nasal-steroid adherence is a plausible moderator |
| Custom vs semi-custom vs OTC MAD efficacy and adherence (Vanderveken 2008; Friedman 2012; Johal 2017; Ramar 2015; AADSM 2025; *Bioengineering* 2025) | — | UNV (no PMIDs retrieved) | Retrieve before any custom-vs-OTC claim |
| TMJ and occlusal side effects | — | UNV | Use the user's stop rules (SUBJECT_ACTIVE §2) |
| Trial advancement usually 50–75% of maximal protrusion | local evidence bundle in `reports/evidence/` | per that bundle | Needs the subject's maximal protrusion |

## Autonomic markers and treatment response (checked 2026-12-16; registry keys)
| Topic | Source | Status | Use |
|---|---|---|---|
| Event-locked pulse-rate response (ΔHR) to apneas/hypopneas; high vs midrange ΔHR: nonfatal CVD aHR 1.60 [1.28-2.00], fatal 1.68, all-cause 1.29; U-shaped with biomarkers; excess risk only in non-sleepy | Azarbarzin et al. 2021, PMID 33406013, `REF:azarbarzin2021_dhr` | AB | Prognostic stratifier from PSG-scored events in OSA cohorts. Oura `rem_hr_surge` is **not** ΔHR (no event locking); don't transfer the hazard ratios |
| Oximetry-derived ΔHRoxi: MACE HR 1.42 (PLSC n=5002), 1.72 (HypnoLaus n=1307); ΔHR modified the PAP-adherence–MACE association | Blanchard et al. 2025, PMID 39978860, `REF:blanchard2025_dhroxi` | AB | Same limits; a question for clinicians, not an Oura readout |
| MAD, 3 months, PSG ECG (n=58, retrospective): NN interval 949.3 → 988.4 ms, LFnu ↓ / HFnu ↑; changes only in AHI responders; **RMSSD unchanged** (P = 0.140); adjusted between-group difference only TP and LF | Kim et al. 2020, PMID 31974381, `REF:kim2020_mad_hrv` | FT | Supports reading **lowest/average HR** (NN interval) for MAD response; does not support RMSSD as the response marker |
| MAS, n=101, PSG ECG (N2): no time-domain HRV change; NN-interval change tracked AHI change | Ucak et al. 2024, PMID 37770793, `REF:ucak2024_mas_hrv` | AB | Counter-evidence: a flat `ln_rmssd` is expected even when the device works |
| OSA therapy (any) meta-analysis: HRV g 0.02 (−0.32, 0.36; 14 studies); MSNA g −1.08; high risk of bias | Dissanayake et al. 2022, PMID 36107126, `REF:dissanayake2022_ans_meta` | AB | HRV is a weak treatment-response marker; sympathetic measures move, HRV mostly doesn't |
| Sleepy (ESS ≥ 10, n=119) vs non-sleepy (n=302) OSA: lower RMSSD (p = 0.028) and HF (p = 0.010) in N2 | Ucak et al. 2024, PMID 38531670, `REF:ucak2024_sleepy_hrv` | AB | Cross-sectional, between-person; doesn't show that raising HRV lowers sleepiness |

## Adjuncts and monitoring
| Topic | Source | Status | Use |
|---|---|---|---|
| SnoreLab vs polygraphy (free app, 19 healthy adults) | Klaus et al. 2021, PMID 34299777 | EX | Measures snoring, not RERAs. "Obstructive-event blind spot" is our inference: a near-zero score doesn't exclude silent RERAs |
| Myofunctional therapy for OSA | Rueda et al., Cochrane 2020, PMID 33141943 | EX | Low-certainty adjunct |
| Myofunctional therapy efficacy (≥30 min/day) | PMID 40716836 | AB (30) | Read the excerpt before stating a dose |
| Positional OSA, pathogenesis and therapy | Joosten et al. 2014, PMID 23669094 | EX | Supine is unmeasured in Oura data; record any positional limits in SUBJECT_ACTIVE §3 |

## Central apnea (TE-CSA)
| Topic | Source | Status | Use |
|---|---|---|---|
| Treatment-emergent CSA prevalence with MAD 3.1–7.8% | Hellemans et al. 2023, PMID 37539639 | AB | MADs can also unmask centrals |
| MADs and TE-CSA: coincidence or causation | Lavigne et al., *Sleep Med* 2026, PMID 41713201 | EX (first author is **Lavigne**, not Dal Fabbro) | |
| CPAP TE-CSA ~8% | — | UNV | |
| AASM CSA guideline, Dec 2025: conditional CPAP, ASV, BPAP-ST and acetazolamide; against BPAP without backup; zolpidem and theophylline removed | Badr et al. 2025, PMID 40820608 | EX | Options are physician questions only |
| TE-CSA resolves with lower inspiratory pressure | Noah et al. 2025, PMID 39655462 | EX | Relevant to any PAP history (SUBJECT_ACTIVE §2) |
| Late-night NREM loop gain (Landry 2018; Puri 2020) | — | UNV | Don't attribute loop gain to the subject without endotyping |

## Surgery and neurostimulation
| Topic | Status | Note |
|---|---|---|
| Unilateral HGNS: complete concentric collapse is typically an exclusion | no source curated yet | **UNV**: check against current labelling, and read the subject's collapse pattern in SUBJECT_ACTIVE §1 |
| Bilateral HGNS (Genio, ACCCESS) 77.2% responder rate | **UNV: company / trade-press reported, pending peer review and FDA PMA; not in PubMed** | Must always carry that label |
| MMA in DISE-defined collapse | Kastoer 2020 (above), EX | |
