# Bellhaven ownership reconciliation

Keeps the CRM's picture of which facilities belong to Bellhaven Senior Living in
line with Bellhaven's own website. It scrapes the website, compares it to the CRM,
and puts every proposed change in a review queue. A person approves or rejects each
one. Only approved changes are written to the CRM.

## Run it

```
./run.sh                               # review app at http://localhost:5057
.venv/bin/python -m bellhaven.pipeline # the daily job on its own (read-only)
.venv/bin/python -m unittest discover tests -v
```

The CRM token is read from `CRM_TOKEN` (environment or a local `.env`, not committed).

## How it works

| Step | File | What it does |
|---|---|---|
| 1. Scrape | `bellhaven/scraper.py` | Collects community links from the home page, About page and every directory page, then reads each community page for name, address, city, state, zip and care offerings. |
| 2. Match | `bellhaven/matcher.py` | Links each location to CRM accounts and classifies it. Pure logic: no network, no writes. |
| 3. Queue | `bellhaven/store.py` | Saves proposals in SQLite and remembers every decision. |
| 4. Review | `app.py` | Shows each proposal with website vs CRM side by side, the evidence, and the exact API calls. Approve or reject. |
| 5. Write | `bellhaven/apply.py` | The only code that changes the CRM. Runs only on approve. |

### Matching rule

A CRM account is the same facility as a website location when it is in the **same
city and state** and has either the **same street address** (after normalising
"Street/St", "Northwest/NW" and so on) or the **same phone number**. A similar name
alone is never a match. Name lookalikes are shown to the reviewer as "considered and
ruled out".

That rule is deliberately strict about names because the data has traps: an
"Amberly Manor" in Colorado, a "Union Square Senior Living" at a different address
in the same town, "New Carlisle, OH" vs "Carlisle, PA".

### Classifications

| Finding | Action |
|---|---|
| Right account, right parent, details current | No change (listed on the "Matched" tab) |
| Right parent, old name / wrong zip | Update the fields |
| Wrong parent or no parent, **no** billing hold | Re-parent the existing account |
| Wrong parent, revenue history **and** open AR | Leave the old account untouched, create a new one under Bellhaven, set `chow_current_account` on the old one |
| Several accounts at one address | Keep one survivor; set `duplicate_of_account` + `Inactive` on the rest and move their contacts to the survivor |
| On the website, not in the CRM | Create an account under Bellhaven, with the website's administrator as its contact |
| Website administrator is not a contact on the account | Add them. If the CRM lists a different Administrator, mark that person inactive. Other roles are never touched. |
| Under Bellhaven in the CRM, not on the website | See "Judgment calls" |

### The billing SOP

One function, `should_preserve_for_billing`, decides it: revenue > 0 **and**
outstanding AR > 0. It is checked when the proposal is made and **again at the moment
of writing**, against a fresh read of the account, in case AR appeared in between.

## What the first run found (35 website locations, 121 CRM accounts)

- **17** clean matches, no change.
- **8** detail fixes: seven outdated names (for example "Sunny Acres Retirement Home" is now "Bellhaven Willow Creek") and one transposed zip (Portsmouth 45626 -> 45662).
- **4** re-parents with no billing hold: Lima and Kettering (from Harborview), Zanesville (from Cedar Trail), Findlay (had no parent).
- **2** change-of-ownership with billing hold: Marietta and Tiffin (Cedar Trail, revenue and open AR). New account created, old one linked.
- **1** sold with billing hold: Bellhaven of Sandusky is not on the website and "Millstone Care of Sandusky" already exists at the same address. Old account linked to it; nothing else touched; no new account created.
- **7** duplicates: Monroe (x2), Kettering (x2), Port Clinton, Erie, Owosso.
- **4** new accounts: Batavia, Carlisle, Union Square, Amberly Manor.
- **2** flagged Needs Review: Alliance and Coldwater.
- **9** administrator updates on existing accounts: five had no Administrator contact; four (Lima, Sycamore Ridge, Saline, Wooster) listed someone the website no longer does. The six new accounts get their administrator in the same approval.
- **1** low-confidence item I rejected: Ashtabula's PO Box.

The website directory says 34 communities but there are 35. Bellhaven Meadows of
Findlay is only linked from the home page banner, so a scraper that only walks the
directory would miss it. The pipeline reports that mismatch on every run.

## Judgment calls

- **Sandusky.** The SOP says to create a new account under the correct parent. The
  correct account already exists under Millstone, so I linked to it instead of
  creating a third record for one building.
- **Alliance and Coldwater.** They are under Bellhaven but not on the website, and no
  other account sits at their address. The website cannot tell me who owns them now,
  so I did not guess a parent or deactivate them. Status `Needs Review` with a note.
- **Kettering.** Three accounts at one address, none under Bellhaven, none with
  revenue, contacts or a matching phone. Nothing in the data separates them. I kept
  the Harborview one because the About page says Harborview joined Bellhaven as a
  whole in 2025, while only "select" Cedar Trail communities did. Marked medium
  confidence so a reviewer looks twice.
- **Ashtabula.** CRM has "PO Box 517", the website has a street address. The field is
  a billing address and a PO Box is a normal billing address, so the app proposes it
  at low confidence with a recommendation to reject. Matched on phone and administrator.
- **Phone numbers.** Many CRM phones differ from the website. I use phone as evidence
  for matching but do not overwrite it: the CRM number may be a billing or direct line.
- **Care type.** "Short-Term Rehabilitation & Nursing" maps to Skilled Nursing and
  "Memory Support" to Memory Care. A community with two offerings keeps its CRM value
  as long as it is one of them.
- **Same address, different care type.** A campus can have separate units (for
  example assisted living and skilled nursing) at one address. So two accounts at one
  address are only treated as duplicates when their care type is the same. If it
  differs, the extra account is flagged `Needs Review` instead of retired. All seven
  duplicates found here share a care type with their survivor.
- **Duplicate with open AR.** If a losing duplicate had revenue and open AR, it would
  be flagged `Needs Review` instead of made `Inactive`. None did.
- **Contacts.** The website lists one administrator per community, so that is the
  only role I update. When the CRM's Administrator is a different person I mark them
  inactive, not deleted, at medium confidence: the website shows they were replaced
  but not where they went. Directors of Nursing, billing coordinators and others are
  left alone because the website says nothing about them.

## Built to run daily

Schedule: `schedule/github-actions-daily.yml` (copy it to `.github/workflows/` and add a `CRM_TOKEN` secret to turn it on) or `schedule/crontab.txt` for a local machine. It is kept out of `.github/` here so it does not run without a token. The
daily job is read-only against the CRM.

Re-runs are safe in three ways:

1. **Decisions are remembered.** Each finding has a fingerprint made from its type,
   the accounts involved and the proposed change. Once approved or rejected, the same
   finding is never queued again.
2. **Applied changes disappear on their own.** After a fix lands, the CRM matches the
   website, so the matcher has nothing to propose. Accounts already marked as
   duplicates or already linked by `chow_current_account` are skipped.
3. **Writes check first.** Before each write the account is re-read. If it no longer
   looks the way it did when proposed, the write is refused. Multi-step changes save
   progress after each call, so a retry cannot create the same account twice.

Also: if a scrape returns under 80% of the previous count, the run stops instead of
flagging healthy accounts as missing from the website. Pending proposals that are no
longer true are withdrawn from the queue automatically.

## What I would do next

- Move the queue from SQLite to a shared database so several reviewers can use it.
- Alert (Slack or email) when the daily run finds something new.
- Run the same pipeline for other operators by adding a scraper per website.

## How I used AI

I directed Claude to build this and checked its work. I had it list every CRM
candidate for every website location before writing any matching rule, compared its
proposals against that list by hand, and had it write tests for the billing SOP and
re-run safety against a fake CRM so nothing was written until I approved it in the app.
