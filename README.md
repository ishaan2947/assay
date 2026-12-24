<picture>
  <source media="(max-width: 640px)" srcset="docs/banner-narrow.svg">
  <img src="docs/banner.svg" width="100%" alt="ASSAY. It drills through the US stock market every night, rejects almost everything, and stays quiet until it strikes something rare.">
</picture>

**[See tonight's survey](https://ishaan2947.github.io/assay/)** · [The ledger](https://ishaan2947.github.io/assay/ledger/) · [How it decides](https://ishaan2947.github.io/assay/method/) · [Why it is built this way](DECISIONS.md)

[![Whether ASSAY is live or in shadow mode, and its last survey](https://ishaan2947.github.io/assay/status.svg)](https://ishaan2947.github.io/assay/)

An assay office tests ore. Every rock that comes in is presumed worthless until the test says otherwise, and most of them are.

ASSAY does that to the stock market. After each close it grades US companies on five kinds of evidence, tries hard to discredit the best of them, and sends one email if anything survives. Most nights nothing does. That is the tool working, so the website counts its days of silence.

It finds ideas to research. It never trades, and it never says to buy.

## The email

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/email-dark.png">
    <img src="docs/email-light.png" width="380" alt="A sample alert on a phone: the company, its price and grade, its core sample, five short bullets with the biggest risk last, and links to its SEC filings.">
  </picture>
  <br>
  <em>A sample. The company is invented, and so are its numbers.</em>
</p>

The words are written by fixed rules. If you add a key, Claude may smooth them, but a version that changes a fact is thrown away.

There is at most one a day, two in any 30 days, and one per company in 90 days. Code enforces those limits, a config file that loosens them is refused, and nothing can lower the bar because it has been quiet. A run that fails opens an issue here instead of sending mail.

## The core sample

Every finalist is drawn as a drill core, and the drawing is an exact chart.

- The drill makes a 100 cm run. The length of core it brings up is the grade.
- Each rock is one layer of evidence, as thick as the points it earned.
- Gold runs only through layers that score 85 or more, one vein for each piece of evidence with full marks.
- Every veto breaks the core.
- The same data gives the same drawing, to the byte.

## How a stock is graded

Fixed rules do the grading, with no AI and no human judgement. [One commented file](config/assay.toml) holds every threshold.

<!-- layers: written by tools/readme.py -->
| Layer | Rock | Points | The question |
|---|---|--:|---|
| **Quality** | granite | 25 | Is this a good business? Return on capital, free cash flow, margins and debt. |
| **Value** | limestone | 20 | Is it cheap against its own past and its sector? What you pay for its operating profit and its free cash. |
| **Dislocation** | breccia | 20 | Has the price broken away from the business? It has to have fallen much further than sales, profit or cash. |
| **Conviction** | conglomerate | 15 | Are several insiders buying with their own money? Purchases on the open market, from the forms they must file. |
| **Momentum** | greensand | 20 | Is the business itself improving? Revenue, margins and operating profit, against a year ago. |
<!-- /layers -->

Each layer is scored from 0 to 100 on its own. Missing data earns nothing, so a gap can only lower a grade. A test tries to break that rule with random companies on every change.

**The acid test.** A stock with a grade of 55 and two strong layers is a finalist. Fourteen tests then look for a reason to throw it out: dilution, a going-concern warning, restated accounts, debt it cannot meet, a value trap, one-off profits, results due within days, and more. One failure is enough, whatever the grade. A question that cannot be answered counts as a failure.

**A strike.** It takes a grade of 75, three strong layers, no vetoes, and fresh and complete data.

## Does it work?

<!-- results: written by tools/readme.py -->
Not known yet. The rules were fixed and committed before any backtest was run. It has not been run, and nothing is claimed until it has.
<!-- /results -->

From now on the [ledger](https://ishaan2947.github.io/assay/ledger/) keeps score: each strike is logged the night it is made and compared with SPY after 30, 90, 180 and 365 days. The entries are chained together, so an old one cannot be quietly changed.

## What it cannot do

- It reads numbers and form codes. A lost customer or a bad product is invisible until it reaches the accounts.
- Companies label the same figure in different ways. When ASSAY cannot find one it scores nothing, so it passes over some good companies.
- It does not grade banks, insurers or property companies, whose accounts lack the figures it reads.
- The replay leaves out dividends, foreign companies and any find that lasted less than a week.
- A high grade describes the past. It is a reason to start reading.

## How it runs

```mermaid
flowchart TD
    SEC["<b>SEC EDGAR</b><br>accounts, insider trades, filings"] --> survey
    FEED["<b>Alpaca</b><br>closing prices"] --> survey
    subgraph night["GitHub Actions, after every close"]
        survey["<b>Survey</b><br>every NYSE and Nasdaq company"] --> drill["<b>Drill</b><br>five layers of evidence"]
        drill --> acid["<b>Acid test</b><br>fourteen ways to fail"]
        acid --> strike{"<b>Strike?</b>"}
    end
    strike -->|always| record[("<b>The record</b><br>ledger, cores, sent mail")]
    record --> site["<b>Website</b><br>GitHub Pages"]
    strike -->|rarely| mail["<b>Email</b><br>Resend"]
    night -.->|if anything breaks| issue["<b>GitHub issue</b>"]
```

- **Nothing to rent.** It runs on GitHub's free runners and pages, with free data and free email.
- **Nights are never doubled or skipped.** Four slots a night share one job. The first to run does the work, and the rest find it done. Holidays, early closes, clock changes and late starts are tested for two years ahead.
- **No email twice.** The intent to send is saved before each email leaves, under a key the provider also remembers. If it is ever unclear whether one went out, it is not sent again.
- **It has to earn its voice.** For its first 14 days it only logs what it would have sent. Then it goes live by itself if its runs were healthy, or opens an issue that says why not.
- **Nothing is hard-wired.** Prices, email and the benchmark sit behind small interfaces.

## Set up your own in five minutes

To look around first, with no keys and an invented market:

```sh
git clone https://github.com/ishaan2947/assay && cd assay
uv run assay demo        # then open demo-site/index.html
```

To run the real thing, fork this repository and then:

1. Get a free [Alpaca](https://app.alpaca.markets) key for prices. Choose paper trading, since no money is involved.
2. Get a free [Resend](https://resend.com/api-keys) key for email. Sign up with the address that should receive alerts.
3. Give your fork its secrets. Each command asks for the value, so none ends up in your shell history.

   ```sh
   gh secret set ALPACA_KEY_ID
   gh secret set ALPACA_SECRET_KEY
   gh secret set RESEND_API_KEY
   gh secret set ALERT_EMAIL
   gh secret set SEC_CONTACT_EMAIL     # The SEC asks automated tools to say who is calling.
   ```

4. Turn on Pages and the schedule, then start the first survey.

   ```sh
   gh api -X POST 'repos/{owner}/{repo}/pages' -f build_type=workflow
   gh workflow enable survey.yml
   gh workflow run survey.yml
   ```

The first survey reads years of accounts and takes about an hour. Later ones take minutes. `gh workflow run test-email.yml` sends you a test email, and `gh workflow run survey.yml -f simulate_failure=true` shows you what a failure looks like.

## Repeat the backtest

It needs no price feed, only an email address for the SEC, about 6 GB of disk and an hour or so.

```sh
SEC_CONTACT_EMAIL=you@example.com uv run assay backtest development --out my-research
SEC_CONTACT_EMAIL=you@example.com uv run assay backtest held-out --out my-research
```

## Working on it

```sh
uv sync
uv run pytest -n auto
uv run ruff check . && uv run mypy
```

| Where | What |
|---|---|
| [`data/`](src/assay/data) | SEC and price feeds, and accounts as they stood on any given day |
| [`scoring/`](src/assay/scoring), [`acid.py`](src/assay/acid.py) | The five layers and the fourteen tests |
| [`pipeline.py`](src/assay/pipeline.py), [`office.py`](src/assay/office.py) | One day from survey to verdict, and a whole night's work around it |
| [`ops/`](src/assay/ops) | The ledger, the outbox, the shadow trial and failure issues |
| [`core_sample/`](src/assay/core_sample) | The drawing |
| [`alerts/`](src/assay/alerts), [`site/`](src/assay/site) | The email and the website |
| [`research/`](src/assay/research) | The backtest |

[DECISIONS.md](DECISIONS.md) records what was chosen, what was turned down, and why.

## Data and licences

Accounts, insider dealings and filings come from [SEC EDGAR](https://www.sec.gov/search-filings), which is in the public domain. Prices come from [Alpaca](https://docs.alpaca.markets/us/docs/about-market-data-api), whose free plan is for personal use and may not be republished. So they feed the sums and the private email, and no Alpaca price is stored or shown in this repository or on the site. The ledger's prices are the ones the SEC publishes weeks later.

The code is under the [MIT licence](LICENSE). The lettering is adapted from Routed Gothic and the body text is National Park, both under the [SIL Open Font License](src/assay/assets/fonts).

ASSAY is a research tool, not financial advice.
