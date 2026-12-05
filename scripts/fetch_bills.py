#!/usr/bin/env python3
import json
import os
import sys
import tempfile
from pathlib import Path

import requests

LEGISCAN_API_URL = "https://api.legiscan.com/"
DATA_PATH = Path("./data/bills.json")
CATEGORIES = {
    "Taxes & Economy",
    "Education",
    "Healthcare",
    "Tech & Energy",
    "Business & Law",
}


def required_env(name):
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value


def legiscan(op, key, **params):
    response = requests.get(
        LEGISCAN_API_URL,
        params={"key": key, "op": op, **params},
        timeout=30,
    )
    response.raise_for_status()
    payload = response.json()
    if payload.get("status") == "ERROR":
        raise RuntimeError(payload)
    return payload


def get_json_field(payload, field):
    value = payload.get(field)
    return value if isinstance(value, dict) else {}


def make_llm_summary(bill_payload, bill_metadata, llm_key):
    from openai import OpenAI

    client = OpenAI(api_key=llm_key)
    bill = get_json_field(bill_payload, "bill")
    text = bill.get("text") or []
    description = bill.get("description") or bill_metadata.get("description") or ""
    title = bill.get("title") or bill_metadata.get("title") or ""
    text_fragments = []
    if isinstance(text, list):
        for item in text[:3]:
            if isinstance(item, dict):
                text_fragments.append(str(item.get("doc") or item.get("url") or ""))

    prompt = f"""Generate neutral Arkansas bill metadata grounded only in the supplied text.
Title: {title}
Description: {description}
Text references: {' '.join(text_fragments)[:12000]}

Return strict JSON with exactly these keys:
- category: one of Taxes & Economy, Education, Healthcare, Tech & Energy, Business & Law
- what_it_does: exactly 2 neutral factual sentences
- supporters_argue: 1-2 neutral sentences summarizing likely or stated support arguments
- critics_argue: 1-2 neutral sentences summarizing likely or stated objections
- fiscal_note: official dollar impact text, or "No fiscal note filed"

Do not invent fiscal amounts or positions. If support or opposition arguments are not supplied, describe general tradeoffs neutrally rather than attributing claims to named groups.
"""

    response = client.chat.completions.create(
        model="gpt-4o-mini",
        temperature=0.1,
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": "You write accurate, nonpartisan legislative summaries."},
            {"role": "user", "content": prompt},
        ],
    )
    summary = json.loads(response.choices[0].message.content)
    if summary.get("category") not in CATEGORIES:
        raise RuntimeError(f"LLM returned invalid category: {summary.get('category')}")
    return summary


def official_url(bill):
    state_link = bill.get("state_link")
    if state_link:
        return state_link
    bill_id = bill.get("bill_id") or ""
    return f"https://arkleg.state.ar.us/Search/LegislativeContent/AllBills?billId={bill_id}"


def atomic_write(data):
    DATA_PATH.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=DATA_PATH.parent, delete=False) as temp:
        json.dump(sorted(data, key=lambda item: item["bill_id"]), temp, indent=2)
        temp.write("\n")
        temp_path = temp.name
    os.replace(temp_path, DATA_PATH)


def main():
    legiscan_key = required_env("LEGISCAN_API_KEY")
    llm_key = required_env("LLM_API_KEY")

    existing = []
    if DATA_PATH.exists():
        existing = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    existing_by_id = {bill["bill_id"]: bill for bill in existing if bill.get("bill_id")}

    sessions = legiscan("getSessionList", legiscan_key, state="AR")
    session_id = None
    for session in (sessions.get("sessions") or {}).values() if isinstance(sessions.get("sessions"), dict) else []:
        if isinstance(session, dict) and str(session.get("year_start") or "").startswith("2027"):
            session_id = session.get("session_id")
            break

    master_params = {"state": "AR"}
    if session_id:
        master_params["session_id"] = session_id
    master = legiscan("getMasterList", legiscan_key, **master_params)
    master_list = master.get("masterlist")
    if not isinstance(master_list, dict):
        raise RuntimeError("LegiScan did not return a masterlist dictionary")

    updated = []
    for key, metadata in master_list.items():
        if not isinstance(metadata, dict):
            continue
        bill_id = metadata.get("bill_number")
        if not bill_id:
            continue

        change_hash = metadata.get("change_hash")
        last_action_date = (metadata.get("last_action_date") or "")[:10]
        previous = existing_by_id.get(bill_id)

        if previous:
            unchanged = (
                previous.get("change_hash") == change_hash
                and previous.get("last_action_date") == last_action_date
            )
            if unchanged:
                updated.append(previous)
                continue

        detail = legiscan("getBill", legiscan_key, id=metadata.get("bill_id"))
        bill = get_json_field(detail, "bill")
        summary = make_llm_summary(detail, metadata, llm_key)

        statuses = bill.get("status")
        status_name = metadata.get("status")
        if isinstance(statuses, dict):
            status_name = statuses.get("status_desc") or status_name

        record = {
            "bill_id": bill_id,
            "title": bill.get("title") or metadata.get("title") or bill_id,
            "category": summary["category"],
            "status": str(status_name or "Unknown"),
            "sponsors": [
                sponsor.get("name")
                for sponsor in (bill.get("sponsors") or [])
                if isinstance(sponsor, dict) and sponsor.get("name")
            ],
            "last_action_date": last_action_date,
            "what_it_does": summary["what_it_does"],
            "supporters_argue": summary["supporters_argue"],
            "critics_argue": summary["critics_argue"],
            "fiscal_note": summary["fiscal_note"],
            "official_url": official_url(bill),
            "calculator_id": previous.get("calculator_id") if previous else None,
            "change_hash": change_hash,
        }
        updated.append(record)

    atomic_write(updated)
    print(f"Synced {len(updated)} Arkansas bills to {DATA_PATH}")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"fetch_bills.py failed: {error}", file=sys.stderr)
        raise
