"""Offline tests. They use made-up accounts and a fake CRM, so they never touch the real one.

    .venv/bin/python -m unittest discover tests -v
"""
import copy
import os
import tempfile
import unittest

from bellhaven import apply, config, matcher, normalize as nz, store

# Every test uses a throwaway database. Tests must never touch the real review queue.
config.DATA_DIR = type(config.DATA_DIR)(tempfile.mkdtemp())
config.DB_PATH = config.DATA_DIR / "review.db"

PARENT = {"account_id": "P1", "name": config.PARENT_NAME}
OTHER = "Cedar Trail Communities (Parent Account)"


def acct(aid, name, street, city="Tiffin", state="OH", zip_="44883", parent="P1", rev=0, ar=0, phone="", **kw):
    parent_name = {"P1": config.PARENT_NAME, "P2": OTHER, "": ""}[parent]
    base = dict(account_id=aid, name=name, parent_id=parent, parent_name=parent_name, billing_street=street,
                billing_city=city, billing_state=state, billing_zip=zip_, care_type="Skilled Nursing", status="Active",
                phone=phone, lifetime_revenue=rev, outstanding_ar=ar, chow_current_account="", duplicate_of_account="", note="")
    base.update(kw)
    return base


def parent_rows():
    return [acct("P1", config.PARENT_NAME, "", "", "", "", parent=""), acct("P2", OTHER, "", "", "", "", parent="")]


def loc(name="Bellhaven of Tiffin", street="45 St Lawrence Dr", city="Tiffin", state="OH", zip_="44883", phone="(111) 111-1111", admin=""):
    return dict(slug=name.lower().replace(" ", "-"), url="http://x/" + name, name=name, street=street, city=city, state=state,
                zip=zip_, care_offerings=["Short-Term Rehabilitation & Nursing"], administrator=admin, phone=phone)


def kinds(proposals):
    return sorted(p["kind"] for p in proposals)


class FakeCRM:
    def __init__(self, accounts):
        self.rows = {a["account_id"]: copy.deepcopy(a) for a in accounts}
        self.calls = []

    def account(self, aid):
        return copy.deepcopy(self.rows[aid])

    def update_account(self, aid, fields):
        self.calls.append(("PATCH", aid, fields)); self.rows[aid].update(fields)

    def create_account(self, fields):
        aid = f"NEW{len(self.rows)}"
        self.calls.append(("POST", aid, fields)); self.rows[aid] = acct(aid, fields["name"], fields["billing_street"])
        self.rows[aid].update(fields)
        return self.account(aid)

    def update_contact(self, cid, fields):
        self.calls.append(("PATCH-contact", cid, fields))

    def create_contact(self, fields):
        self.calls.append(("POST-contact", fields["account_id"], fields))
        return {"contact_id": "C-NEW", **fields}


class Normalising(unittest.TestCase):
    def test_street_abbreviations(self):
        self.assertEqual(nz.street("1250 NW Franklin Street"), nz.street("1250 Northwest Franklin St"))
        self.assertEqual(nz.street("199 Barks Rd W"), nz.street("199 Barks Road West"))
        self.assertEqual(nz.street("3313 Wilmington Pike"), nz.street("3313 Wilmington Pk"))
        self.assertNotEqual(nz.street("118 Union Square Dr"), nz.street("240 Market St"))


class BillingSOP(unittest.TestCase):
    def test_revenue_and_ar_means_preserve(self):
        self.assertTrue(matcher.should_preserve_for_billing({"lifetime_revenue": 84000, "outstanding_ar": 12400}))

    def test_revenue_without_ar_can_move(self):
        self.assertFalse(matcher.should_preserve_for_billing({"lifetime_revenue": 47000, "outstanding_ar": 0}))

    def test_ar_without_revenue_can_move(self):
        self.assertFalse(matcher.should_preserve_for_billing({"lifetime_revenue": 0, "outstanding_ar": 500}))

    def test_wrong_parent_with_revenue_and_ar_creates_new_account(self):
        accounts = parent_rows() + [acct("A1", "Bellhaven of Tiffin", "45 St Lawrence Dr", parent="P2", rev=84000, ar=12400)]
        p = [x for x in matcher.build_proposals([loc()], accounts, []) if x["kind"] != "confident_match"]
        self.assertEqual(kinds(p), ["chow_new_account"])
        create, link = p[0]["actions"][:2]
        self.assertEqual(create["op"], "create_account")
        self.assertEqual(create["fields"]["parent_id"], "P1")
        self.assertEqual(link["fields"], {"chow_current_account": "$new_id"})   # the ONLY change to the old account

    def test_wrong_parent_without_ar_is_moved_directly(self):
        accounts = parent_rows() + [acct("A1", "Cedar Trail of Tiffin", "45 Saint Lawrence Drive".replace("Saint", "St"), parent="P2", rev=47000)]
        p = matcher.build_proposals([loc()], accounts, [])
        self.assertEqual(kinds(p), ["reparent"])
        self.assertEqual(p[0]["actions"][0]["fields"], {"parent_id": "P1", "name": "Bellhaven of Tiffin"})


class Matching(unittest.TestCase):
    def test_same_name_different_city_is_not_a_match(self):
        accounts = parent_rows() + [acct("A1", "Bellhaven of Tiffin", "918 S Nevada Ave", city="Colorado Springs", state="CO")]
        p = matcher.build_proposals([loc()], accounts, [])
        self.assertIn("create_account", kinds(p))

    def test_po_box_account_matches_on_phone(self):
        accounts = parent_rows() + [acct("A1", "Bellhaven of Tiffin", "PO Box 517", phone="111-111-1111")]
        p = matcher.build_proposals([loc()], accounts, [])
        self.assertEqual(kinds(p), ["address_review", "confident_match"])
        self.assertEqual([x for x in p if x["kind"] == "address_review"][0]["recommend"], "reject")

    def test_duplicate_points_at_survivor_and_goes_inactive(self):
        accounts = parent_rows() + [acct("A1", "Bellhaven of Tiffin", "45 St Lawrence Dr", phone="(111) 111-1111"),
                                    acct("A2", "Bellhaven of Tiffin", "45 Saint Lawrence Drive".replace("Saint", "St"))]
        dup = [x for x in matcher.build_proposals([loc()], accounts, []) if x["kind"] == "mark_duplicate"][0]
        self.assertEqual(dup["actions"][0]["account_id"], "A2")
        self.assertEqual(dup["actions"][0]["fields"]["duplicate_of_account"], "A1")
        self.assertEqual(dup["actions"][0]["fields"]["status"], "Inactive")

    def test_same_address_different_care_type_is_not_auto_retired(self):
        accounts = parent_rows() + [acct("A1", "Bellhaven of Tiffin", "45 St Lawrence Dr", phone="(111) 111-1111"),
                                    acct("A2", "Bellhaven of Tiffin Assisted Living", "45 St Lawrence Dr", care_type="Assisted Living")]
        p = matcher.build_proposals([loc()], accounts, [])
        self.assertNotIn("mark_duplicate", kinds(p))
        flagged = [x for x in p if x["kind"] == "duplicate_needs_review"][0]
        self.assertEqual(flagged["actions"][0]["fields"]["status"], "Needs Review")
        self.assertNotIn("duplicate_of_account", flagged["actions"][0]["fields"])

    def test_not_on_website_and_sold_with_ar_links_to_new_owner(self):
        accounts = parent_rows() + [acct("A1", "Bellhaven of Sandusky", "2715 Columbus Ave", city="Sandusky", rev=130000, ar=5200),
                                    acct("A2", "Millstone Care of Sandusky", "2715 Columbus Ave", city="Sandusky", parent="P2")]
        p = matcher.build_proposals([], accounts, [])
        self.assertEqual(kinds(p), ["chow_link_existing"])
        self.assertEqual(p[0]["actions"][0]["fields"], {"chow_current_account": "A2"})

    def test_not_on_website_and_no_successor_is_flagged(self):
        accounts = parent_rows() + [acct("A1", "Bellhaven of Coldwater", "90 N Michigan Ave", city="Coldwater", state="MI")]
        p = matcher.build_proposals([], accounts, [])
        self.assertEqual(p[0]["actions"][0]["fields"]["status"], "Needs Review")
        self.assertNotIn("parent_id", p[0]["actions"][0]["fields"])


def contact(cid, aid, name, title="Administrator", active=True):
    return dict(contact_id=cid, account_id=aid, name=name, title=title, is_active=active)


class Contacts(unittest.TestCase):
    def setUp(self):
        self.accounts = parent_rows() + [acct("A1", "Bellhaven of Tiffin", "45 St Lawrence Dr")]

    def _contact_actions(self, contacts):
        p = [x for x in matcher.build_proposals([loc(admin="Walt Osei")], self.accounts, contacts) if x["kind"] == "contact_update"]
        return p[0]["actions"] if p else None

    def test_administrator_already_a_contact_means_no_proposal(self):
        self.assertIsNone(self._contact_actions([contact("C1", "A1", "Walt Osei")]))

    def test_missing_administrator_is_added(self):
        actions = self._contact_actions([contact("C1", "A1", "Pat Nurse", "Director of Nursing")])
        self.assertEqual([a["op"] for a in actions], ["create_contact"])           # the nurse is left alone
        self.assertEqual(actions[0]["fields"], {"account_id": "A1", "name": "Walt Osei", "title": "Administrator"})

    def test_replaced_administrator_is_made_inactive(self):
        actions = self._contact_actions([contact("C1", "A1", "Old Admin")])
        self.assertEqual(actions[0], {"op": "update_contact", "contact_id": "C1", "label": "Old Admin -> inactive", "fields": {"is_active": False}})
        self.assertEqual(actions[1]["op"], "create_contact")

    def test_new_account_gets_its_administrator(self):
        p = matcher.build_proposals([loc(admin="Walt Osei")], parent_rows(), [])
        create, add_contact = p[0]["actions"]
        self.assertEqual(add_contact["fields"]["account_id"], "$new_id")
        crm = FakeCRM(parent_rows())
        config.DB_PATH = type(config.DATA_DIR)(tempfile.mkdtemp()) / "review.db"
        db = store.connect(); store.save_run(db, p, 1, 2)
        apply.apply_proposal(db, crm, store.list_by_status(db, "pending")[0])
        self.assertEqual([c[0] for c in crm.calls], ["POST", "POST-contact"])
        self.assertEqual(crm.calls[1][1], crm.calls[0][1])                          # contact attached to the new account


class RerunSafety(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        config.DATA_DIR = type(config.DATA_DIR)(self.tmp)
        config.DB_PATH = config.DATA_DIR / "review.db"
        self.db = store.connect()
        self.accounts = parent_rows() + [acct("A1", "Bellhaven of Tiffin", "45 St Lawrence Dr", parent="P2", rev=84000, ar=12400),
                                         acct("A3", "Old Name", "1 Main St", city="Lima")]
        self.locs = [loc(), loc("Bellhaven of Lima", "1 Main St", "Lima")]

    def test_rejected_item_is_not_proposed_again(self):
        first = store.save_run(self.db, matcher.build_proposals(self.locs, self.accounts, []), 2, 4)
        self.assertEqual(first["new"], 2)
        rename = [p for p in store.list_by_status(self.db, "pending") if p["kind"] == "update_fields"][0]
        store.decide(self.db, rename["key"], "rejected")
        second = store.save_run(self.db, matcher.build_proposals(self.locs, self.accounts, []), 2, 4)
        self.assertEqual((second["new"], second["decided"], second["pending"]), (0, 1, 1))
        self.assertEqual(len(store.list_by_status(self.db, "pending")), 1)

    def test_approved_chow_writes_two_calls_and_next_run_is_clean(self):
        store.save_run(self.db, matcher.build_proposals(self.locs, self.accounts, []), 2, 4)
        chow = [p for p in store.list_by_status(self.db, "pending") if p["kind"] == "chow_new_account"][0]
        crm = FakeCRM(self.accounts)
        before = crm.account("A1")
        steps = apply.apply_proposal(self.db, crm, chow)
        store.decide(self.db, chow["key"], "approved", "", {"steps": steps})
        self.assertEqual([c[0] for c in crm.calls], ["POST", "PATCH"])
        after = crm.account("A1")
        changed = {k for k in after if after[k] != before[k]}
        self.assertEqual(changed, {"chow_current_account"})            # old account otherwise untouched
        self.assertEqual(after["parent_id"], "P2")
        # Next day's run against the updated CRM: Tiffin is now a clean match, nothing new to review.
        again = matcher.build_proposals(self.locs, list(crm.rows.values()), [])
        self.assertEqual([p["kind"] for p in again if "Tiffin" in p["title"]], ["confident_match"])

    def test_apply_refuses_if_crm_changed_since_proposal(self):
        store.save_run(self.db, matcher.build_proposals(self.locs, self.accounts, []), 2, 4)
        rename = [p for p in store.list_by_status(self.db, "pending") if p["kind"] == "update_fields"][0]
        crm = FakeCRM(self.accounts)
        crm.rows["A3"]["name"] = "Someone Else Renamed It"
        with self.assertRaises(apply.StaleProposal):
            apply.apply_proposal(self.db, crm, rename)
        self.assertEqual(crm.calls, [])


if __name__ == "__main__":
    unittest.main()
