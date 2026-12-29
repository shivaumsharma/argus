# Argus

Finds groups of fake accounts that abuse promo and referral offers. A single fake account looks ordinary on its own, so Argus looks at what accounts share, like a device, a payment method or a referral chain, and flags whole groups for a person to review.

**[Open the live demo](https://argus-fraud-demo.onrender.com)** (free hosting, so the first load can take a minute) · [Visual explainer](docs/explainer.html)

[![CI](https://github.com/shivaumsharma/argus/actions/workflows/ci.yml/badge.svg)](https://github.com/shivaumsharma/argus/actions/workflows/ci.yml)

## How it works

1. **Link the accounts.** Every account is a point, and accounts are joined when they share a device, payment method, network or referral.
2. **Find the groups.** Tightly linked accounts are grouped together using graph clustering (connected components, then Louvain).
3. **Score each group** on behaviour, like many signups in a short burst, near-identical orders, or accounts that go quiet right after claiming a bonus.
4. **Look for innocent explanations.** Families, hostels and offices also share devices, so a separate rules step looks for signs a group is genuine and clears it.
5. **Write the case.** Only then does an AI model write a plain-English summary for a human reviewer. It never makes the decision, and nothing in the code bans, blocks or moves money.

## Key results

- On a test set of 7,500 made up accounts, run once and never tuned on, it found 85% of the harder rings. It wrongly flagged 1 of 40 planted genuine groups.
- On real fake review data (YelpChi), the groups it flags are 99.2% fake accounts. They hold 17% of all the fake accounts. It is built to catch coordinated groups, not lone fraudsters.
- On a real Bitcoin transaction graph (Elliptic), what it flags is illicit 7.3 times more often than the base rate.
- On those two real data sets, a group counts as flagged when most of its members are labelled fraud. The numbers show how clean the groups are. They are not the result of a blind test.
- Accounts that share nothing at all are invisible to it. An attack test confirms this directly.
- The same detector also runs on a Kafka event stream. Replaying the test set through it gives the same 166 groups as the batch run.
- The scoring API answers half of requests within 25 ms and 95% within 53 ms at 99 requests per second. This was measured on a laptop.
- A Spark version of the features matches DuckDB on every row up to 9.7 million events. DuckDB was 28 times faster at that size on one laptop.

No real payment company data is used. Everything runs on public research data or generated data.

## Built with

- **Detection:** Python, NetworkX, Louvain community detection and scikit-learn.
- **Data pipeline:** Kafka (Redpanda) and DuckDB. The features are [plain SQL](sql/features) with window functions. The same features also run on [Spark](backend/spark).
- **Serving:** FastAPI and Docker, load tested with Locust. The dashboard uses Streamlit.
- **Tracking and monitoring:** MLflow for results. A weekly GitHub Actions job checks for data drift.

The AI summary step works without an API key. It then uses a labelled template.

## Run it

```bash
python -m venv venv && source venv/bin/activate   # on Windows: venv\Scripts\activate
pip install -r requirements-dev.txt
python -m pytest                                  # 161 tests, the Kafka, Spark and PostgreSQL ones are skipped without them
python -m backend.pipeline.run_pipeline           # run the detector on the saved dataset
python -m backend.pipeline.eval                   # score it against the answer key
python -m backend.build_demo_db                   # load the saved case write-ups
streamlit run frontend/streamlit_app.py           # open the dashboard
```

## More detail

- [Results and methodology](docs/RESULTS.md): every test, dataset and caveat, including CTU-13 botnet traffic and the Amazon review data.
- [Architecture and known limits](docs/ARCHITECTURE.md): the design stage by stage, and why it is detection only.
- [Streaming, scoring and monitoring](docs/PRODUCTION.md): the Kafka pipeline, the API, MLflow and the drift report.
- [SQL investigation](sql/README.md): the IEEE-CIS fraud data in PostgreSQL, 8 investigation queries and 2 tuning tests. Optional, and not yet run on the real data.
- [All commands](docs/COMMANDS.md): external validation, stress tests and the API server.

Built by Shivaum Shekhar Sharma. Assisted by Claude. [MIT licence](LICENSE).
