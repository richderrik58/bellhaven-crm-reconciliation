"""The daily job: scrape -> read CRM -> match -> queue proposals. It never writes to the CRM.

    python -m bellhaven.pipeline
"""
import json
import sys
from . import config, matcher, scraper, store
from .crm import CRM


def run() -> dict:
    db = store.connect()
    locations, info = scraper.scrape()

    previous = store.previous_location_count(db)
    if previous and len(locations) < previous * config.MIN_SCRAPE_RATIO:
        msg = (f"Scrape returned {len(locations)} locations, down from {previous}. "
               "Stopping so a broken website does not flag healthy accounts.")
        raise SystemExit(msg)

    crm = CRM()
    accounts, contacts = crm.accounts(), crm.contacts()
    proposals = matcher.build_proposals(locations, accounts, contacts)

    note = ""
    if info["directory_says"] != len(locations):
        note = (f'Directory says {info["directory_says"]} communities; found {len(locations)}. '
                f'Linked outside the directory: {", ".join(info["only_linked_elsewhere"]) or "none"}.')
    counts = store.save_run(db, proposals, len(locations), len(accounts), note)

    config.DATA_DIR.mkdir(exist_ok=True)
    (config.DATA_DIR / "locations.json").write_text(json.dumps(locations, indent=2))
    return {"locations": len(locations), "accounts": len(accounts), "findings": len(proposals), **counts, "note": note}


if __name__ == "__main__":
    summary = run()
    print(f'Scraped {summary["locations"]} locations, read {summary["accounts"]} CRM accounts, {summary["findings"]} findings.')
    print(f'New for review: {summary["new"]} | still waiting: {summary["pending"]} | '
          f'already decided (skipped): {summary["decided"]} | withdrawn: {summary["withdrawn"]}')
    if summary["note"]:
        print("Note:", summary["note"])
    sys.exit(0)
