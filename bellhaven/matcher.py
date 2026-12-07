"""Step 2. Link each website location to CRM accounts and decide what should change.

Nothing here talks to the network or writes anything. It takes the scraped
locations plus a snapshot of the CRM and returns a list of proposals. That makes
the logic easy to test and safe to re-run.

How a match is decided
----------------------
A CRM account is treated as THE SAME FACILITY as a website location when it is in
the same city and state AND one of these is true:
  * the street address is the same once abbreviations are normalised, or
  * the phone number is the same (covers accounts that bill to a PO Box).
A similar name alone is never enough. Lookalikes are shown to the reviewer as
"considered and ruled out" so they can see the system did not miss them.

What happens next
-----------------
  0 accounts  -> propose creating one under the Bellhaven parent.
  1+ accounts -> pick one survivor, fix it if needed, and mark the rest duplicates.
Accounts under the Bellhaven parent that match no website location are "stale":
either ownership changed (another account exists at that address) or they need a
human to look at them.

The billing SOP (should_preserve_for_billing) is checked every time a parent
would change.
"""
import hashlib
import json
from datetime import date
from . import config, normalize as nz


# ---------------------------------------------------------------- the billing SOP
def should_preserve_for_billing(account: dict) -> bool:
    """SOP: revenue history AND outstanding AR > 0 means billing needs the old
    account kept exactly as it is. We then create/link a new account instead of
    changing the parent."""
    return (account.get("lifetime_revenue") or 0) > 0 and (account.get("outstanding_ar") or 0) > 0


# ---------------------------------------------------------------- small helpers
def _key(kind: str, targets: list[str], changes: dict) -> str:
    """A stable fingerprint for a proposal. Same finding tomorrow = same key, so a
    decided proposal is never raised again."""
    raw = json.dumps([kind, sorted(targets), changes], sort_keys=True)
    return hashlib.sha1(raw.encode()).hexdigest()[:16]


def _money(n) -> str:
    return f"${(n or 0):,.0f}"


def _acct_line(a: dict) -> str:
    return (f'{a["name"]} ({a["account_id"]}) | {a["billing_street"]}, {a["billing_city"]}, '
            f'{a["billing_state"]} {a["billing_zip"]} | parent: {a["parent_name"] or "none"} | '
            f'revenue {_money(a["lifetime_revenue"])}, AR {_money(a["outstanding_ar"])}')


def crm_care_types(location: dict) -> list[str]:
    return [config.CARE_TYPE_MAP.get(o, o) for o in location["care_offerings"]]


def _is_live(a: dict) -> bool:
    """Skip parent accounts and accounts an earlier run already retired."""
    return ("(Parent Account)" not in a["name"]
            and not a["duplicate_of_account"] and not a["chow_current_account"])


# ---------------------------------------------------------------- matching
def match_signals(loc: dict, a: dict, contacts: list[dict]) -> dict:
    same_city = nz.same_place(loc["city"], loc["state"], a["billing_city"], a["billing_state"])
    return {
        "same_city": same_city,
        "street": same_city and nz.street(loc["street"]) == nz.street(a["billing_street"]),
        "zip": loc["zip"] == a["billing_zip"],
        "phone": bool(nz.phone(loc["phone"])) and nz.phone(loc["phone"]) == nz.phone(a["phone"]),
        "administrator": any(c["name"] == loc["administrator"] and c["is_active"] for c in contacts),
        "name": nz.name(loc["name"]) == nz.name(a["name"]),
    }


def is_same_facility(sig: dict) -> bool:
    return sig["same_city"] and (sig["street"] or sig["phone"])


def _shared_name_words(loc: dict, a: dict) -> set:
    generic = {"bellhaven", "of", "at", "care", "center", "senior", "living", "nursing", "&",
               "rehabilitation", "health", "manor", "gardens", "village", "estates", "place", "court"}
    return (set(nz.name(loc["name"]).split()) & set(nz.name(a["name"]).split())) - generic


def _signal_text(sig: dict) -> str:
    labels = [("street", "same street address"), ("zip", "same zip"), ("phone", "same phone"),
              ("administrator", "website administrator is a CRM contact"), ("name", "same name")]
    return ", ".join(text for k, text in labels if sig[k]) or "city only"


# ---------------------------------------------------------------- main entry point
def build_proposals(locations: list[dict], accounts: list[dict], contacts: list[dict],
                    today: str | None = None) -> list[dict]:
    today = today or date.today().isoformat()
    parent = next(a for a in accounts if a["name"] == config.PARENT_NAME)
    pid = parent["account_id"]
    by_account = {}
    for c in contacts:
        by_account.setdefault(c["account_id"], []).append(c)
    live = [a for a in accounts if _is_live(a)]

    proposals: list[dict] = []
    matched_ids: set[str] = set()

    def add(kind, title, summary, evidence, actions, targets, changes, confidence="high",
            recommend="approve", location=None, website=None, crm=None):
        proposals.append({
            "key": _key(kind, targets, changes), "kind": kind, "title": title, "summary": summary,
            "evidence": evidence, "actions": actions, "confidence": confidence,
            "recommend": recommend, "location_slug": (location or {}).get("slug", ""),
            "website": website or location, "crm": crm or [],
        })

    for loc in locations:
        scored = [(a, match_signals(loc, a, by_account.get(a["account_id"], []))) for a in live]
        same = [(a, s) for a, s in scored if is_same_facility(s)]
        lookalikes = [a for a, s in scored if not is_same_facility(s)
                      and (len(_shared_name_words(loc, a)) >= 2
                           or (s["same_city"] and _shared_name_words(loc, a)))]
        web_line = (f'Website: {loc["name"]} | {loc["street"]}, {loc["city"]}, {loc["state"]} {loc["zip"]} | '
                    f'{", ".join(loc["care_offerings"])} | {loc["url"]}')
        ruled_out = [f'Considered and ruled out (different address): {_acct_line(a)}' for a in lookalikes]

        # ---------- no account at all -> create one
        if not same:
            fields = _new_account_fields(loc, pid, f"Created {today} from the Bellhaven website ({loc['url']}). No existing CRM account at this address.")
            add("create_account", f'Create account: {loc["name"]}',
                "This community is on the Bellhaven website but no CRM account exists at its address.",
                [web_line, "No CRM account shares this street address or phone number in this city."] + ruled_out,
                [{"op": "create_account", "fields": fields, "save_as": "new_id"}] + _admin_for_new_account(loc),
                [loc["slug"]], {"create": loc["slug"]}, location=loc, crm=lookalikes,
                confidence="high" if not lookalikes else "medium")
            continue

        # ---------- pick the survivor
        def rank(pair):
            a, s = pair
            return (a["parent_id"] == pid,                                   # already under Bellhaven
                    (a["lifetime_revenue"] or 0) > 0 or (a["outstanding_ar"] or 0) > 0,  # has billing history
                    s["phone"], s["administrator"],                          # matches the live website
                    len([c for c in by_account.get(a["account_id"], []) if c["is_active"]]),
                    s["name"],
                    _lineage(a),                                             # tie-break: known acquired operator
                    a["account_id"])                                         # final, repeatable tie-break
        same.sort(key=rank, reverse=True)
        (survivor, sig), losers = same[0], same[1:]
        tie = len(same) > 1 and rank(same[0])[:-2] == rank(same[1])[:-2]     # equal on every real signal
        matched_ids.update(a["account_id"] for a, _ in same)
        evidence = [web_line, f"CRM match: {_acct_line(survivor)}", f"Why it matches: {_signal_text(sig)}."]
        if losers:
            evidence.append(f"{len(same)} CRM accounts sit at this address. Survivor chosen in this order: already under "
                            "Bellhaven, has billing history, matches website phone/administrator, most active contacts.")
        if tie:
            evidence.append("NOTE: the candidates tied on every data signal (no revenue, no contacts, no phone match). "
                            f"Survivor picked by lineage: {survivor['parent_name'] or 'no parent'} is the operator Bellhaven "
                            "absorbed most completely per the website's About page. This is a judgment call.")

        # field fixes the survivor needs regardless of parent
        fixes, expect = {}, {}
        if survivor["name"].strip() != loc["name"]:
            fixes["name"], expect["name"] = loc["name"], survivor["name"]
        if survivor["billing_zip"] != loc["zip"] and sig["street"]:
            fixes["billing_zip"], expect["billing_zip"] = loc["zip"], survivor["billing_zip"]
        if survivor["care_type"] not in crm_care_types(loc):
            fixes["care_type"], expect["care_type"] = crm_care_types(loc)[0], survivor["care_type"]

        wrong_parent = survivor["parent_id"] != pid
        new_account_pending = False

        if wrong_parent and should_preserve_for_billing(survivor):
            # ---------- SOP: keep the old account untouched, create a new one, link them
            new_account_pending = True
            fields = _new_account_fields(loc, pid, f"Created {today}: change of ownership. Facility now operated by Bellhaven. "
                                         f"Previous account {survivor['account_id']} ({survivor['parent_name'] or 'no parent'}) kept for billing.")
            add("chow_new_account", f'Change of ownership (billing hold): {loc["name"]}',
                f'The CRM account sits under {survivor["parent_name"] or "no parent"}, but the facility is on the Bellhaven website. '
                f'It has revenue history ({_money(survivor["lifetime_revenue"])}) AND outstanding AR ({_money(survivor["outstanding_ar"])}), '
                "so per the billing SOP the old account is left untouched, a new account is created under Bellhaven, "
                "and the old one points to it through chow_current_account.",
                evidence + ["SOP check: revenue history > 0 AND outstanding AR > 0 -> do NOT re-parent."],
                [{"op": "create_account", "fields": fields, "save_as": "new_id"},
                 {"op": "update_account", "account_id": survivor["account_id"],
                  "fields": {"chow_current_account": "$new_id"},
                  "expect": {"chow_current_account": "", "parent_id": survivor["parent_id"]}}]
                + _admin_for_new_account(loc),
                [survivor["account_id"]], {"chow_new": loc["slug"]}, location=loc, crm=[survivor])
        elif wrong_parent:
            # ---------- no billing constraint -> move the existing account
            fields = {"parent_id": pid, **fixes}
            why_ok = ("no revenue history" if not (survivor["lifetime_revenue"] or 0) > 0 else "no outstanding AR")
            add("reparent", f'Move under Bellhaven: {loc["name"]}',
                f'The CRM account sits under {survivor["parent_name"] or "no parent"}, but the facility is on the Bellhaven website. '
                f'It has {why_ok}, so per the billing SOP the existing account is re-parented directly.'
                + (f' Also updates: {", ".join(k for k in fixes)}.' if fixes else ""),
                evidence + [f'SOP check: revenue {_money(survivor["lifetime_revenue"])}, AR {_money(survivor["outstanding_ar"])} -> safe to re-parent.'],
                [{"op": "update_account", "account_id": survivor["account_id"], "fields": fields,
                  "expect": {"parent_id": survivor["parent_id"], **expect}, "sop_recheck": True}],
                [survivor["account_id"]], fields, location=loc, crm=[survivor],
                confidence="medium" if tie else "high")
        elif fixes:
            # ---------- right parent, stale details
            changed = "; ".join(f'{k}: "{expect[k]}" -> "{v}"' for k, v in fixes.items())
            add("update_fields", f'Fix details: {loc["name"]}',
                f"The account is correctly under Bellhaven but its details are out of date. {changed}.",
                evidence, [{"op": "update_account", "account_id": survivor["account_id"], "fields": fixes, "expect": expect}],
                [survivor["account_id"]], fixes, location=loc, crm=[survivor])
        else:
            add("confident_match", f'Match, no change: {loc["name"]}', "Linked to the right account under the right parent. Nothing to change.",
                evidence, [], [survivor["account_id"]], {"ok": loc["slug"]}, location=loc, crm=[survivor])

        # ---------- contacts: is the administrator named on the website a contact on this account?
        if not new_account_pending:
            _contact_proposal(add, loc, survivor, by_account.get(survivor["account_id"], []), web_line)

        # billing address is a PO Box: show it, but recommend leaving it alone
        if nz.is_po_box(survivor["billing_street"]) and not wrong_parent:
            add("address_review", f'Billing address is a PO Box: {loc["name"]}',
                f'CRM has "{survivor["billing_street"]}"; the website shows "{loc["street"]}". The field is a BILLING address '
                "and a PO Box is a normal place to send invoices, so the recommendation is to reject this change.",
                evidence, [{"op": "update_account", "account_id": survivor["account_id"],
                            "fields": {"billing_street": loc["street"]}, "expect": {"billing_street": survivor["billing_street"]}}],
                [survivor["account_id"]], {"billing_street": loc["street"]}, confidence="low", recommend="reject",
                location=loc, crm=[survivor])

        # ---------- everything else at this address is a duplicate
        for dup, dsig in losers:
            if new_account_pending:
                continue  # the survivor will be a brand-new account; the next daily run links duplicates to it
            if dup["care_type"] and survivor["care_type"] and dup["care_type"] != survivor["care_type"]:
                # Same address but a different care type may be a separate unit on one campus
                # (for example assisted living and skilled nursing), not a duplicate. A person decides.
                fields = {"status": "Needs Review",
                          "note": f"{today}: shares an address with {survivor['account_id']} ({loc['name']}) but has a different care type "
                                  f"({dup['care_type']} vs {survivor['care_type']}). Could be a separate unit on the same campus or a duplicate."}
                kind, title = "duplicate_needs_review", f'Same address, different care type: {dup["name"]}'
                summary = ("Another account sits at this address with a different care type. It may be a separate unit on the same campus, "
                           "so it is flagged for review instead of being retired as a duplicate.")
                moves = []
            elif should_preserve_for_billing(dup):
                fields = {"status": "Needs Review",
                          "note": f"{today}: looks like a duplicate of {survivor['account_id']} ({loc['name']}) but has revenue and open AR. Billing to confirm before it is retired."}
                kind, title = "duplicate_needs_review", f'Possible duplicate with open AR: {dup["name"]}'
                summary = "Same address as the surviving account, but it has revenue and outstanding AR, so it is flagged instead of retired."
                moves = []
            else:
                fields = {"duplicate_of_account": survivor["account_id"], "status": "Inactive",
                          "note": f"{today}: duplicate of {survivor['account_id']} ({loc['name']}). Same facility at {loc['street']}, {loc['city']}."}
                kind, title = "mark_duplicate", f'Duplicate: {dup["name"]} -> {loc["name"]}'
                summary = (f'Same facility as {survivor["name"]} ({survivor["account_id"]}). Mark this copy Inactive and point '
                           "duplicate_of_account at the survivor. Its contacts move to the survivor so no one is lost.")
                moves = [{"op": "update_contact", "contact_id": c["contact_id"], "label": c["name"],
                          "fields": {"account_id": survivor["account_id"]}}
                         for c in by_account.get(dup["account_id"], [])]
            add(kind, title, summary,
                [web_line, f"Survivor: {_acct_line(survivor)}", f"This copy: {_acct_line(dup)}",
                 f"Why it is the same facility: {_signal_text(dsig)}.",
                 f'Why this copy loses: {_loser_reason(dup, dsig, survivor, sig, pid)}']
                + ([f'Contacts that move to the survivor: {", ".join(m["label"] for m in moves)}'] if moves else []),
                [{"op": "update_account", "account_id": dup["account_id"], "fields": fields,
                  "expect": {"duplicate_of_account": "", "status": dup["status"]}}] + moves,
                [dup["account_id"], survivor["account_id"]],
                {k: v for k, v in fields.items() if k != "note"}, location=loc, crm=[survivor, dup],
                confidence="medium" if tie else "high")

    # ---------- accounts under Bellhaven that are no longer on the website
    for a in live:
        if a["parent_id"] != pid or a["account_id"] in matched_ids:
            continue
        successors = [b for b in live if b["account_id"] != a["account_id"] and b["parent_id"] != pid
                      and nz.same_place(a["billing_city"], a["billing_state"], b["billing_city"], b["billing_state"])
                      and nz.street(a["billing_street"]) == nz.street(b["billing_street"])]
        base = [f"CRM: {_acct_line(a)}", "Not found on the Bellhaven website (checked every community page by address and phone)."]
        if successors:
            s = successors[0]
            base.append(f"Another account exists at the same address under a different parent: {_acct_line(s)}")
            if should_preserve_for_billing(a):
                add("chow_link_existing", f'Sold - link to new owner (billing hold): {a["name"]}',
                    f'This facility is no longer a Bellhaven community and an account for it already exists under {s["parent_name"]}. '
                    f'The Bellhaven account has revenue ({_money(a["lifetime_revenue"])}) AND outstanding AR ({_money(a["outstanding_ar"])}), '
                    "so per the billing SOP it is left exactly as it is. The only change is chow_current_account pointing to the new owner's account. "
                    "No new account is created because the correct one already exists.",
                    base + ["SOP check: revenue history > 0 AND outstanding AR > 0 -> do NOT re-parent."],
                    [{"op": "update_account", "account_id": a["account_id"], "fields": {"chow_current_account": s["account_id"]},
                      "expect": {"chow_current_account": "", "parent_id": pid}}],
                    [a["account_id"], s["account_id"]], {"chow_current_account": s["account_id"]}, crm=[a, s])
            else:
                fields = {"duplicate_of_account": s["account_id"], "status": "Inactive",
                          "note": f"{today}: no longer on the Bellhaven website. Facility now under {s['parent_name']} as {s['account_id']}."}
                add("mark_duplicate", f'Sold - retire old account: {a["name"]}',
                    f'This facility is no longer a Bellhaven community and an account already exists under {s["parent_name"]}. '
                    "No billing hold applies, so this copy is marked Inactive and pointed at the current account.",
                    base, [{"op": "update_account", "account_id": a["account_id"], "fields": fields,
                            "expect": {"duplicate_of_account": "", "status": a["status"]}}],
                    [a["account_id"], s["account_id"]], {k: v for k, v in fields.items() if k != "note"}, crm=[a, s])
        elif a["status"] == "Active":
            hold = " It has revenue and open AR, so billing should be told." if should_preserve_for_billing(a) else ""
            fields = {"status": "Needs Review",
                      "note": f"{today}: listed under Bellhaven in the CRM but not on the Bellhaven website. Possibly sold or closed; new owner unknown. Parent left unchanged until confirmed."}
            add("flag_stale", f'Not on website - flag for review: {a["name"]}',
                "This account is under the Bellhaven parent but the community is not on the website, and no other CRM account "
                "exists at its address. The website alone cannot say who owns it now, so the parent is left alone and the "
                "account is set to Needs Review with a note." + hold,
                base + ["No other CRM account shares this address."],
                [{"op": "update_account", "account_id": a["account_id"], "fields": fields, "expect": {"status": "Active", "parent_id": pid}}],
                [a["account_id"]], {"status": "Needs Review"}, crm=[a], confidence="medium")
    return proposals


ADMIN_TITLE = "Administrator"


def _admin_for_new_account(loc: dict) -> list[dict]:
    """A brand-new account starts with the website's administrator as its contact."""
    if not loc.get("administrator"):
        return []
    return [{"op": "create_contact", "label": loc["administrator"],
             "fields": {"account_id": "$new_id", "name": loc["administrator"], "title": ADMIN_TITLE}}]


def _contact_proposal(add, loc: dict, account: dict, contacts: list[dict], web_line: str) -> None:
    """The website names one administrator per community. If that person is not an
    active contact on the account, propose adding them. If the CRM lists a DIFFERENT
    active Administrator, that person has been replaced, so mark them inactive.
    Other roles (Director of Nursing, Billing Coordinator...) are never touched:
    the website says nothing about them."""
    admin = loc.get("administrator")
    if not admin or any(c["name"] == admin and c["is_active"] for c in contacts):
        return
    listed = ", ".join(f'{c["name"]} ({c["title"]})' for c in contacts if c["is_active"]) or "none"
    evidence = [web_line, f"Website administrator: {admin}", f"Active CRM contacts on {account['name']} ({account['account_id']}): {listed}"]
    actions = []
    for c in contacts:  # a different person currently holds the Administrator title
        if c["is_active"] and c["title"] == ADMIN_TITLE and c["name"] != admin:
            actions.append({"op": "update_contact", "contact_id": c["contact_id"], "label": f'{c["name"]} -> inactive',
                            "fields": {"is_active": False}})
    former = next((c for c in contacts if c["name"] == admin and not c["is_active"]), None)
    if former:
        actions.append({"op": "update_contact", "contact_id": former["contact_id"], "label": f"{admin} -> active again",
                        "fields": {"is_active": True}})
    else:
        actions.append({"op": "create_contact", "label": admin,
                        "fields": {"account_id": account["account_id"], "name": admin, "title": ADMIN_TITLE}})
    replaced = [a["label"].split(" -> ")[0] for a in actions if a["fields"].get("is_active") is False]
    if replaced:
        summary = (f'The website lists {admin} as administrator. The CRM still lists {", ".join(replaced)} as Administrator. '
                   f'Add {admin} and mark {", ".join(replaced)} inactive so reps stop contacting the wrong person.')
    else:
        summary = f"The website lists {admin} as administrator, and the account has no Administrator contact. Add {admin}."
    add("contact_update", f'Administrator: {loc["name"]}', summary, evidence, actions,
        [account["account_id"]], {"administrator": admin}, confidence="medium" if replaced else "high",
        location=loc, crm=[account])


def _lineage(a: dict) -> int:
    """Higher is better. Accounts under an operator Bellhaven is known to have absorbed rank first."""
    order = config.ACQUIRED_PARENTS
    return len(order) - order.index(a["parent_name"]) if a["parent_name"] in order else 0


def _new_account_fields(loc: dict, parent_id: str, note: str) -> dict:
    return {"name": loc["name"], "parent_id": parent_id, "billing_street": loc["street"],
            "billing_city": loc["city"], "billing_state": loc["state"], "billing_zip": loc["zip"],
            "care_type": crm_care_types(loc)[0], "phone": loc["phone"], "status": "Active", "note": note}


def _loser_reason(dup, dsig, survivor, ssig, pid) -> str:
    if survivor["parent_id"] == pid and dup["parent_id"] != pid:
        return f'the survivor is already under Bellhaven; this copy is under {dup["parent_name"] or "no parent"}.'
    if (ssig["phone"] or ssig["administrator"]) and not (dsig["phone"] or dsig["administrator"]):
        return "the survivor matches the website's phone/administrator; this copy does not."
    return ("nothing in the data separates the copies (no revenue, no contacts, no phone match on any of them). "
            f"The survivor was picked by lineage: {survivor['parent_name'] or 'no parent'} is the operator Bellhaven absorbed "
            "most completely per the website's About page. Judgment call, hence medium confidence.")
