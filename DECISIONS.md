# Decisions

What was chosen, what was turned down, and why. Limits, prices and terms of outside services were read on 24 December 2026.

1. [Which stocks are surveyed](#1-which-stocks-are-surveyed)
2. [Where prices come from](#2-where-prices-come-from)
3. [How accounts are read](#3-how-accounts-are-read)
4. [How a stock is scored](#4-how-a-stock-is-scored)
5. [Why these thresholds](#5-why-these-thresholds)
6. [The acid test](#6-the-acid-test)
7. [Email that cannot repeat itself](#7-email-that-cannot-repeat-itself)
8. [Where the record lives](#8-where-the-record-lives)
9. [When it runs](#9-when-it-runs)
10. [What happens when something breaks](#10-what-happens-when-something-breaks)
11. [The shadow trial](#11-the-shadow-trial)
12. [The backtest](#12-the-backtest)
13. [The drawing and the website](#13-the-drawing-and-the-website)
14. [What testing changed](#14-what-testing-changed)

## 1. Which stocks are surveyed

**Chosen:** every company with common stock on the New York Stock Exchange or Nasdaq, taken from the SEC's own list each night, then filtered by price, trading volume and size.

**Turned down:** the S&P 1500 itself. Its member list belongs to S&P. The usual free stand-in is the holdings file of an index fund, but BlackRock's terms forbid robots and even deep links. A rule that anybody can work out again beats a list that cannot be shown.

**Cost:** the result overlaps the index without matching it. Some smaller companies are in, and a few members are out.

Banks, insurers, property companies and funds are counted but never drilled. Their accounts have no free cash flow, operating margin or net debt in the sense these layers use, and a grade built on missing figures would mean nothing.

## 2. Where prices come from

**Chosen:** [Alpaca's free plan](https://docs.alpaca.markets/us/docs/about-market-data-api). It gives consolidated closing prices once they are 15 minutes old, history back to 2016, and 200 requests a minute.

| Turned down | Why |
|---|---|
| [Massive](https://massive.com/pricing), formerly Polygon | [Personal use only](https://massive.com/legal/market-data-terms-of-service) as well. Five requests a minute and two years of history are too few for five-year comparisons |
| Stooq | Now asks for a browser check. Getting a script past it would be wrong |
| Yahoo Finance | Its terms forbid automated collection |
| Nasdaq's screener | Undocumented, and it hung when tried |

**Consequence:** [Alpaca's terms](https://files.alpaca.markets/disclosures/library/TermsAndConditions.pdf) allow personal use and forbid public display. So its prices are used in sums and in the private email, and nowhere else. They are not in the record, the logs, the caches or the website. Readings based on price are rounded to coarse steps, so no price can be worked back out of a published score, and returns are given to the whole percent.

The ledger still needs prices that people can check. The SEC publishes closing prices in its [fails-to-deliver files](https://www.sec.gov/data-research/sec-markets-data/fails-deliver-data), two to six weeks late, and those are in the public domain. The ledger adds them when they appear, with a link to the file.

Prices sit behind [one interface](src/assay/data/prices/base.py). A provider declares whether its prices may be published, and the rest follows from that.

## 3. How accounts are read

**Chosen:** the SEC's [company facts](https://www.sec.gov/search-filings/edgar-application-programming-interfaces), read by the date each figure was filed. The live run and the backtest use the same code, so neither can see a figure before it was public.

Companies tag the same figure in different ways and report some quarters only as part of a longer period. So each concept has an ordered list of tags, and missing quarters are worked out from the periods that contain them. If the pieces do not join up into a full year, the figure is treated as unknown.

Every night's changes come from the SEC's daily index, so only companies that filed something are fetched again. Requests stay below the SEC's limit of ten a second and carry a contact address, as [it asks](https://www.sec.gov/os/accessing-edgar-data).

## 4. How a stock is scored

**Chosen:** points are only ever added. Each piece of evidence earns between nothing and its full points along a straight line, and an unknown one earns nothing. Forgetting a figure can therefore never raise a score. A test tries to break that with random companies.

**Turned down:** averaging over whatever is known, which rewards companies for reporting less. Also turned down: learned weights, because a model fitted to the past would have quietly used up the backtest.

- Readings are rounded to the published step in the direction that hurts the stock, and layers are rounded down. Anybody can recompute a score from its page.
- Where the accounts are silent, the worst case is assumed. Unreported debt counts as every liability the company has. An unreported interest bill counts as 10% of its debt.
- Share counts are believed only when two separate reports of them agree. Otherwise a company that reports just one of its share classes would look absurdly cheap.

An AI model takes no part in any score.

## 5. Why these thresholds

They come from ordinary rules of thumb and were committed before a backtest existed, as the history of [`config/assay.toml`](config/assay.toml) shows.

- **Quality weighs most (25).** A cheap, beaten-down stock is only interesting if the business is good.
- **Conviction weighs least (15).** Most good stocks have no insider buying at any given time, so a high grade must be possible without it.
- **Everything else weighs 20.**
- **The bar is 75, with three strong layers.** Two perfect layers earn at most 45, so no single story can carry a stock over the bar.
- **A cluster means several people.** One buyer earns nothing for number. Four earn full marks.

They will not be changed to improve the backtest. If the results are poor, the results are poor.

## 6. The acid test

Grades say how good the evidence looks. The [fourteen tests](src/assay/acid.py) ask what would make it wrong, and any one of them can reject a stock whatever its grade.

**An unanswered question is a rejection.** If the interest bill, the auditor's opinion or the next results date cannot be established, the stock is turned down and its page says so. That costs some good finds. The alternative is an alert with a hole in it.

Going-concern warnings are looked for in the text of the filings, because no tag for them can be relied on. Sentences that say the opposite are recognised.

## 7. Email that cannot repeat itself

**Chosen:** [Resend's free plan](https://resend.com/docs/knowledge-base/resend-sending-limits), 100 emails a day. Without a domain it [delivers only to the account's own address](https://resend.com/docs/knowledge-base/403-error-resend-dev-domain), which is all this needs. It also remembers an [idempotency key](https://resend.com/docs/dashboard/emails/idempotency-keys) for 24 hours. Any ordinary mail server can take its place.

The order of work makes a repeat impossible:

1. The strike goes into the ledger.
2. A place in the outbox is reserved, if the limits allow one. The limits are counted from reservations, not from emails that arrived.
3. The record is saved and pushed.
4. The intent to send is saved and pushed.
5. The email goes out under its fixed key, and the receipt is saved.

A crash can strike between any two of these. A rerun then finishes the same email under the same key. After 20 hours the provider can no longer be trusted to spot a repeat, so the email is abandoned. **A lost alert is better than two.**

A strike held back by the limits is still in the ledger. If it still passes every test on a later night when there is room, it is sent then.

The limits also exist as types in [`config.py`](src/assay/config.py). A config file that raises them does not load.

**An AI model can smooth the wording, but only if asked.** The words are written by rules and need no help, so this is off unless the owner adds a key. It would cost about a cent an alert, and [GitHub's free models](https://github.blog/changelog/2026-07-01-github-models-is-being-fully-retired-on-july-30-2026/) closed in July 2026.

[The editor](src/assay/alerts/polish.py) gets each fact in brackets and has to return every one word for word. Between them it may add only words from a short list, such as *and*, *while* and *yet*. That leaves no way to add a number, in digits or in words, or a name, a reason or an opinion. One breach and its whole version is thrown away. It never sees the biggest risk, so it cannot soften it. It never sees the price or the recipient either.

So far it has only been tested against a stand-in for Claude, because a real call costs money.

## 8. Where the record lives

**Chosen:** plain JSON on a branch called `state` in this repository. It is free, public, versioned, and outlives any cache.

**Turned down:** Actions caches and artifacts, which expire. A database, which costs money or an account. Committing to `main`, which would bury the code's history under nightly data.

Every ledger entry carries the hash of the one before, so an old entry cannot be changed without breaking all that follow. Saving never forces a push. If anything else has written to the branch, the run stops. A [rule on GitHub](https://github.com/ishaan2947/assay/rules) also refuses to let anybody, the owner included, rewrite or delete the branch.

## 9. When it runs

**Chosen:** four slots a night by the New York clock, at 22:52, 00:37, 06:37 and 12:37. GitHub starts scheduled jobs late and sometimes drops them. The first slot to run does the work, and the rest find it done.

- The first slot comes after 22:00, when the SEC [stops taking filings](https://www.sec.gov/page/edgar-how-do-i-determine-status-my-filing) for the day. Insider purchases are often filed late in the evening.
- [Schedules can name a time zone](https://github.blog/changelog/2026-03-19-github-actions-late-march-2026-updates/), so daylight saving needs no code.
- The session to work comes from the exchange calendar, not from the date the job starts. A run that starts three days late still works the right one. The calendar is computed, and tests compare it with an independent one.
- [GitHub switches schedules off](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/disable-and-enable-workflows) after 60 days without activity. Every scheduled run switches its own back on, which is reported to restart the count, and each night's push to the record is activity too.

## 10. What happens when something breaks

A run that falls short of its data checks is a failure, not a quiet night. It is saved in the record, shown on the front page beside the last good one, and [reported as an issue](src/assay/ops/issues.py). One open issue is kept for each kind of trouble, with a comment for each repeat, and it is closed when a run succeeds.

The workflow itself stays green in that case, because the record and the website were still updated properly. It turns red when the plumbing fails, and that is reported as an issue too.

## 11. The shadow trial

For 14 days strikes are logged and nobody is told. Then ASSAY goes live by itself, if at least 90% of its scheduled runs were healthy and no two in a row were missed. Runs started by hand never count. If the trial is not passed, it keeps running over the latest 14 days, and an issue says what is wrong.

Strikes made in the trial stay in the ledger, marked as such, and are measured like any other.

## 12. The backtest

**The question** is what ASSAY would have found if it had run in the past, and what became of it.

**The data** is the SEC's alone: company facts, filing lists, [insider transactions](https://www.sec.gov/data-research/sec-markets-data/insider-transactions-data-sets), [volumes for each security](https://www.sec.gov/data-research/sec-markets-data/marketstructuredata-security) and the fails-to-deliver prices. Alpaca would have been easier, but its list holds only companies that still exist. The SEC's old files name everything that traded, including what later failed. They need no licence either, so anybody can repeat the study.

**Two periods.** 2013 to 2018 is for finding mistakes in the machinery, and that run is given no price from after 2018. 2019 onwards is held out. [The code refuses](src/assay/research/study.py) to score it twice, or before the same thresholds have been through the first period.

**Doubts count against ASSAY.**

- A sudden fall that might be a split is a loss, unless some report of the share count confirms the split. A sudden jump is not a gain without the same proof.
- A stock that stops trading is sold at its last price.
- Each stock pays 0.2% on the way in and again on the way out. SPY pays nothing.
- Averages need at least ten results. Each comes with a 90% range, found by redrawing whole runs of months, because stocks found together rise and fall together.
- The distance shown in the chart, 180 days, was fixed before any result was seen.

**What it cannot see** is listed beside the results on the [method page](https://ishaan2947.github.io/assay/method/#backtest).

## 13. The drawing and the website

**The core is a chart first.** One centimetre is one point. Textures come from a hand-written random generator seeded by the evidence itself, so the same data gives the same bytes on any machine, and a test holds the result to a known fingerprint.

**Lettering is drawn as shapes,** because pictures on GitHub and in email cannot load fonts. Email gets a PNG, since many clients block SVG.

**The website is plain files.** It has no framework, no trackers and nothing loaded from elsewhere, and a strict content policy says so to the browser. It works without JavaScript, which only adds the search box in the core library and keeps the day counts current. The full record would take years to outgrow GitHub's limits: a finalist's page and pictures come to about 200 KB.

**Tools:** Python with type hints checked strictly, `uv` for a locked environment, `polars` for the larger tables, `pydantic` so that a typo in the config is an error.

## 14. What testing changed

Things that looked right until something checked them:

- **Spin-offs passed for crashes.** A company that hands a division to its shareholders sees its price drop overnight. That scored as a dislocation. Falls are now measured on prices with spin-offs and dividends added back.
- **Some splits were counted twice.** Accounts restate share counts for a split up to the day they are released, and the code did it again. Comparing the replay with the live run brought it to light.
- **Missing debt raised a score.** For a company with negative equity, guessing its unreported debt turned an undefined return on capital into a huge one. A test with random companies found it.
- **The SEC's file names cannot be guessed.** Folders and spellings change from year to year, so links are now read from its pages.
