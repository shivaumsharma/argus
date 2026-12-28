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

- On real fake-review data (YelpChi), 99.2% of the accounts it flags are fake, but it only finds 17% of them. It is built to catch coordinated groups, not lone fraudsters.
- On a real Bitcoin transaction graph (Elliptic), what it flags is illicit 7.3 times more often than the base rate.
- On a test set of 7,500 made-up accounts, run once and never tuned on, it found 85% of the harder rings and wrongly flagged 1 of 40 planted genuine groups.
- Accounts that share nothing at all are invisible to it. An attack test confirms this directly.

No real payment-company data is used. Everything runs on public research data or generated data.

## Built with

Python, NetworkX, Louvain community detection, scikit-learn, Streamlit and FastAPI. The AI write-up layer works without an API key by falling back to a labelled template.

## Run it

```bash
python -m venv venv && source venv/bin/activate   # on Windows: venv\Scripts\activate
pip install -r requirements-dev.txt
python -m pytest                                  # 55 tests
python -m backend.pipeline.run_pipeline           # run the detector on the saved dataset
python -m backend.pipeline.eval                   # score it against the answer key
python -m backend.build_demo_db                   # load the saved case write-ups
streamlit run frontend/streamlit_app.py           # open the dashboard
```

## More detail

- [Results and methodology](docs/RESULTS.md): every test, dataset and caveat, including CTU-13 botnet traffic and the Amazon review data.
- [Architecture and known limits](docs/ARCHITECTURE.md): the design stage by stage, and why it is detection only.
- [All commands](docs/COMMANDS.md): external validation, stress tests and the API server.

Built by Shivaum Shekhar Sharma. Assisted by Claude. [MIT licence](LICENSE).
