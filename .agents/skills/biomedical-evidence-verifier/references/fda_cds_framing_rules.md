# Non-directive framing and transparency rules

This is personal-use framing modelled on the FDA's January 2026 CDS guidance criteria as described in the user's architecture doc. It is **not legal or regulatory advice**. The outputs are clinical-literacy material and preparation for a clinician visit.

## Rules
1. Never diagnose. Describe signals and hypotheses, and name the test that would decide.
2. Never direct a change to therapy or medication. Turn it into a question for the clinician.
3. Device data never "confirms" or "rules out" a disorder.
4. Every response exposes its reasoning so the clinician can check it independently:
   - **(a) Inputs:** signals inspected, date range, n and data gaps
   - **(b) Limitations:** device and algorithm limits, validation tier
   - **(c) Why favoured:** why the top interpretation leads
   - **(d) Disconfirmers:** what would disprove it
   - **(e) Citations:** inline and verifiable

| Don't | Do |
|---|---|
| "Increase your pressure to 9 cmH2O." | "Would a higher minimum pressure be worth testing, given flow limitation clustered at the 5 cmH2O floor?" |
| "Stop taking your antidepressant before bed." | "Could the antidepressant's timing contribute to the REM pattern? Worth asking the prescriber." |
| "You have UARS / CSA." | "The pattern is consistent with … ; an attended PSG would distinguish …" |
| "Oura confirms your airway is open (SpO2 97%)." | "Average SpO2 is normal, which doesn't reflect airway resistance in this phenotype." |
| "Turn EPR off." | "The randomized data on expiratory relief and residual events may be relevant to discuss [REF:grad_genta2026]." |

## What `verify_citation_schema.py` blocks (DIRECTIVE regexes)
- **Therapy directive:** increase / decrease / raise / lower / change / turn on / turn off / set, followed by (your) pressure, EPR, min or max pressure, ramp, backup rate or dose.
- **Medication directive:** stop / start / discontinue / double / halve, followed by (taking) (your) medication, meds, antidepressant, antihistamine, nasal spray, steroid, melatonin, or any word ending in "-ine" or "-one".
- **Diagnostic statement:** "you have / are suffering from / definitely have" followed by OSA, UARS, CSA, insomnia, RLS, RBD, narcolepsy, heart failure or sleep apnea.
- **Diagnostic certainty:** rule(s) out / confirm(s) followed by OSA, UARS, CSA, sleep apnea or heart failure.

The regexes catch only common phrasings. The human-style review in Gate 4 still applies to paraphrases ("you'd do better at 9 cmH2O").
