"""Step 3b. Write an APPROVED proposal to the CRM. This is the only code that changes CRM data.

Before each write we re-read the account and confirm it still looks the way it did
when the proposal was made. If someone changed it in the meantime, we stop instead
of overwriting their work. Progress is saved after every call, so a retry after a
failure never creates the same account twice.
"""
from . import matcher, store


class StaleProposal(Exception):
    pass


def apply_proposal(db, crm, proposal: dict) -> list[dict]:
    done = (proposal.get("result") or {}).get("steps", [])
    saved = (proposal.get("result") or {}).get("saved", {})
    steps = list(done)

    for i, action in enumerate(proposal["actions"]):
        if i < len(done):
            continue  # finished in an earlier attempt

        # "$new_id" stands for the id of an account created earlier in this same proposal
        fields = {k: (saved.get(v[1:], v) if isinstance(v, str) and v.startswith("$") else v)
                  for k, v in action["fields"].items()}

        if action["op"] == "update_account":
            current = crm.account(action["account_id"])
            for field, expected in action.get("expect", {}).items():
                if (current.get(field) or "") != (expected or ""):
                    raise StaleProposal(f'{current["name"]}: {field} is now "{current.get(field)}", '
                                        f'expected "{expected}". The CRM changed since this was proposed. Re-run the pipeline.')
            if action.get("sop_recheck") and "parent_id" in fields and matcher.should_preserve_for_billing(current):
                raise StaleProposal(f'{current["name"]} now has revenue and outstanding AR. '
                                    "The billing SOP forbids re-parenting it. Re-run the pipeline.")
            if fields.get("note") and current.get("note"):
                fields["note"] = current["note"] + " | " + fields["note"]   # never overwrite someone's note
            crm.update_account(action["account_id"], fields)
            after = crm.account(action["account_id"])
            steps.append({"op": "update_account", "account_id": action["account_id"], "sent": fields,
                          "now": {k: after.get(k) for k in fields}})
        elif action["op"] == "create_account":
            created = crm.create_account(fields)
            if action.get("save_as"):
                saved[action["save_as"]] = created["account_id"]
            steps.append({"op": "create_account", "account_id": created["account_id"], "sent": fields})
        elif action["op"] == "create_contact":
            created = crm.create_contact(fields)
            steps.append({"op": "create_contact", "contact_id": created.get("contact_id"), "sent": fields})
        elif action["op"] == "update_contact":
            crm.update_contact(action["contact_id"], fields)
            steps.append({"op": "update_contact", "contact_id": action["contact_id"], "sent": fields})
        else:
            raise ValueError(f'Unknown action {action["op"]}')

        store.save_progress(db, proposal["key"], {"steps": steps, "saved": saved})
    return steps
