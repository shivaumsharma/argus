# Every command

The full command list, moved here from the README. The README's "Run it" section has the short path.

## Commands

```bash
python -m venv venv
venv\Scripts\pip install -r requirements.txt          # Windows
# source venv/bin/activate && pip install -r requirements.txt   # macOS/Linux

python -m backend.generate_data                        # Day 1 — synthetic accounts + planted rings/confounders
python -m backend.pipeline.run_pipeline                 # Stages 1-5 — graph, clustering, scoring, filter
python -m backend.pipeline.eval                          # precision/recall vs. ground truth
python -m backend.llm_investigate                        # Stage 8 — LLM case writeups (set GEMINI_API_KEY or GOOGLE_API_KEY for live mode)
python -m backend.confidence_calibration                 # does self-reported LLM confidence track ground truth?
python -m backend.fairness_audit                          # does the confounder false-positive rate skew by geographic tier?
python -m backend.cost_threshold_sensitivity               # real ₹ FN cost + assumption-labeled FP cost -> does the "right" threshold shift?
python -m backend.scale_stress_test                        # reruns the pipeline at 10x/50x account count, reports real runtime
python -m backend.fraudar_analysis                         # independent FRAUDAR densest-subgraph cross-check (standalone, read-only)
python -m backend.adversarial_recommender.run --force        # one round: generate attack, characterize gap, draft + simulate a recommendation
python -m backend.compliance_report                      # auto-generates docs/COMPLIANCE_SUMMARY.md from the live audit_log
python -m backend.demo_failure_injection                 # proves the pipeline survives missing device/IP/instrument data
python -m backend.adversarial_stress_test                 # finds where detection actually breaks (see Known Limitations)
python -m backend.concurrent_attack_stress_test            # 8 simultaneous evasive rings + a baseline-controlled interference check
python -m backend.infra_resilience_test                     # LLM-call resilience + malformed-record handling, both tested for real
python -m backend.time_drift_simulation                     # does detection decay across 4 sequential periods of evolving fraud tactics?
python -m backend.adversarial_evasion                         # does restructuring the sharing graph itself (sparsify/mimic/spread) evade detection?
python -m backend.snapshot                                  # freezes data/raw + the DB as the live-injection demo's reset point
python -m backend.live_injection hard 9                      # CLI version of the dashboard's live-injection control

python -m backend.external_validation.run both              # same Stage 2/3 clustering vs. real YelpChi + Amazon fraud labels
python -m backend.external_validation.elliptic                # same clustering vs. a real Bitcoin transaction graph
python -m backend.external_validation.ctu13                    # same clustering vs. real CTU-13 botnet C2 netflow data

streamlit run frontend/streamlit_app.py                    # dashboard, including the live-injection demo page
uvicorn backend.api:app --reload                          # optional: read-only REST API over the same store
```

Stage 8 tries the configured LLM provider, then degrades gracefully to the **Gemini free tier** (`GEMINI_API_KEY` or `GOOGLE_API_KEY`, no billing required — get one at [aistudio.google.com/apikey](https://aistudio.google.com/apikey)) and finally to a clearly-labeled deterministic template writeup. With no credentials at all, the pipeline still runs end to end on the template. Model choice matters here: the newest `gemini-3.6-flash` turned out to carry a free-tier quota of only 20 requests/**day** (not minute) per project — it's a brand-new model, presumably still ramping up its free allocation — so Stage 8 uses `gemini-flash-lite-latest` instead, whose free tier is roughly 1,000 requests/day and ~30/minute, comfortably enough for a full investigation run.
