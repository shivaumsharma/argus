# Argus

**Fraud lives between accounts, not inside them.**

[![CI](https://github.com/shivaumsharma/argus/actions/workflows/ci.yml/badge.svg)](https://github.com/shivaumsharma/argus/actions/workflows/ci.yml) · Razorpay AI Buildathon 2026, Track 02 (AI Risk Manager) · [Visual explainer](docs/explainer.html)

## The idea

A promo/referral abuse ring is built so that every account, viewed alone, looks ordinary: a real-looking phone number, a plausible order, no red flag. Scoring one row at a time cannot catch it, however good the model. The signal only exists across rows: the same device behind thirteen "different" signups, one payment instrument reused across accounts, a referral chain that pays out in hours instead of weeks.

So Argus treats it as a graph problem, and keeps the decision deterministic and explainable:

1. **Build an entity graph.** Accounts are nodes; edges are shared devices, payment instruments, IP subnets and referral links, weighted by signal strength. Every edge records which signal made it.
2. **Cluster it.** Connected components over device/instrument edges (near-certain), then Louvain community detection over everything (catches rings that share only IP and timing).
3. **Score each cluster** on behavior: signup burst, templated order values, claim-then-dormant pattern, post-signup engagement.
4. **Look for innocence.** Households, hostels, offices and organic referral trees are also dense clusters. An explicit rule stage looks for evidence a cluster is legitimate and suppresses the flag.
5. **Only then an LLM**, and only to write a plain-English case for a human analyst. It never decides. Output is bounded to `HOLD_BONUS` / `MANUAL_REVIEW` / `NO_ACTION`; **no code path bans, blocks or moves money.**

Every flag traces to a specific graph edge and a specific feature score, which is what the RBI's FREE-AI framework (Aug 2025) asks of fraud-detection AI: explainable and auditable by design.

## Results

**On the synthetic cohort** (7,500 accounts; 40 hard rings, 40 soft rings, 40 planted legitimate confounders; frozen seed, run once, never tuned against):

| Metric | Value |
|---|---|
| Hard-signal ring recall | 100% (40/40) |
| Soft-signal ring recall | 85.0% (34/40) |
| Confounder false-positive rate | 2.5% (1/40) |
| Cluster-level precision | 98.7% |

**On real, independently-labeled data** (the same unmodified clustering; node-level, not ring-level, so not comparable to the table above):

| Dataset | Domain | Recall | Precision | Note |
|---|---|---|---|---|
| YelpChi | fake-review collusion | 17.0% | 99.2% (6.8x base rate) | 1,143 accounts flagged |
| Elliptic | Bitcoin transactions | 24.4% | 72.0% (7.3x) | 829 flagged; a classifier ensemble recovers 97.7% of the graph-unreachable fraud |
| CTU-13 | botnet C2 traffic | 21.4% (3/14 hosts) | 100% | not fraud data at all; FRAUDAR recalls more (57.1%) at 11.4% precision |
| Amazon | fake-review collusion | 1.1% | 9 of 11 | too small a sample to read as a rate |

### How to read these numbers

- **The synthetic 100% is close to guaranteed by construction.** The generator makes hard rings share a device, and Stage 2 finds shared-device groups. The soft-ring recall and the confounder false-positive rate are the informative synthetic numbers. Louvain's resolution parameter has no effect on this dataset at all (identical communities from 0.1 to 4.0), another sign the planted rings are cleanly separable. Weight the real-data table over the synthetic one.
- **Recall on real data is modest on purpose.** Graph clustering finds *coordinated* abuse and says nothing about isolated one-off fraud. Where a coordinated group existed, precision was high.
- **No Razorpay data or API is used.** Everything runs on synthetic or public research data. How the approach performs on Razorpay-native signals is untested.
- **Known blind spot:** accounts sharing *no* attribute of any kind are invisible to this method. The adversarial-evasion test confirms it directly (0% recall at zero shared attributes, 100% as soon as a shared IP subnet exists).

Full methodology, every sweep and every caveat: [`docs/RESULTS.md`](docs/RESULTS.md) and the per-topic docs it links.

## Defense only

Argus detects and recommends. It has no enforcement path and nothing aimed at a real platform. Its adversarial modules fabricate *synthetic* accounts inside disposable copies of this project's own dataset to measure where the detector breaks; they contain no network code. Details in [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md#defense-only).

## Run it

```bash
python -m venv venv
venv\Scripts\pip install -r requirements-dev.txt        # Windows (macOS/Linux: source venv/bin/activate first)
python -m pytest                                         # 55 tests, ~10s (15 more need PostgreSQL)
python -m backend.pipeline.run_pipeline                  # Stages 1-5 on the frozen dataset
python -m backend.pipeline.eval                          # precision/recall vs. ground truth
python -m backend.build_demo_db                          # loads the saved case writeups (no LLM key needed)
streamlit run frontend/streamlit_app.py                  # the dashboard
```

The LLM layer needs no key: with none set it falls back to a clearly-labeled template. Every other command (external validation, stress tests, adversarial tests, API server) is in [`docs/COMMANDS.md`](docs/COMMANDS.md).

CI runs the test suite on every push: Stages 1-5 scored against ground truth, unit tests for the filter, clustering, graph build and data-loading guardrails, a check that no detection-time function reads ground truth, and the adversarial-evasion findings.

## Layout

```
backend/pipeline/            Stages 1-5: graph, clustering, features, confounder filter, eval
backend/llm_investigate.py   bounded case-writeup layer (never decides)
backend/external_validation/ the same clustering on YelpChi, Amazon, Elliptic, CTU-13, ULB, IEEE-CIS
backend/adversarial_*.py     red-team measurements against our own synthetic data
frontend/                    Streamlit dashboard
tests/                       pytest suite
sql/                         optional: IEEE-CIS in PostgreSQL, 8 investigation queries, 2 tuning tests (sql/README.md)
data/                        frozen synthetic dataset, ground truth, stored results
docs/                        architecture, results, and one doc per study
```

Start with [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) for the stage-by-stage design and [known limitations](docs/ARCHITECTURE.md#known-limitations-honest).

Assisted by Claude.

## License

[MIT](LICENSE)
