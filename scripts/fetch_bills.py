#!/usr/bin/env python3
import json
import os
import sys
import tempfile
import time
from pathlib import Path

import requests

LEGISCAN_API_URL = "https://api.legiscan.com/"
GEMINI_API_URL = (
    "https://generativelanguage.googleapis.com/v1beta/models/"
    "gemini-2.5-flash:generateContent"
)
DATA_PATH = Path("./data/bills.json")
CATEGORIES = {
    "Taxes & Economy",
    "Education",
    "Healthcare",
    "Tech & Energy",
    "Business & Law",
}
STATUS_MAP = {
    1: "Introduced",
    2: "Engrossed",
    3: "Enrolled",
    4: "Passed",
    5: "Vetoed",
    6: "Failed",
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
    bill = get_json_field(bill_payload, "bill")
    text = bill.get("text") or []
    description = bill.get("description") or bill_metadata.get("description") or ""
    title = bill.get("title") or bill_metadata.get("title") or ""
    text_fragments = []
    if isinstance(text, list):
        for item in text[:3]:
            if isinstance(item, dict):
                text_fragments.append(str(item.get("doc") or item.get("url") or ""))

    prompt = f"""You write accurate, nonpartisan legislative summaries.
Generate neutral Arkansas bill metadata grounded only in the supplied text.
Title: {title}
Description: {description}
Text references: {' '.join(text_fragments)[:12000]}

Return strict JSON with exactly these keys:
- category: one of Taxes & Economy, Education, Healthcare, Tech & Energy, Business & Law
- what_it_does: exactly 2 neutral factual sentences
- supporters_argue: 1-2 neutral sentences summarizing likely or stated support arguments
- critics_argue: 1-2 neutral sentences summarizing likely or stated objections
- fiscal_note: official dollar impact text, or "No fiscal note filed"

Do not invent fiscal amounts or positions. If support or opposition arguments are not supplied, describe general tradeoffs neutrally rather than attributing claims to named groups."""

    response = requests.post(
        GEMINI_API_URL,
        headers={
            "x-goog-api-key": llm_key,
            "Content-Type": "application/json",
        },
        json={
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.1,
                "responseMimeType": "application/json",
            },
        },
        timeout=45,
    )
    response.raise_for_status()
    data = response.json()
    raw_text = data["candidates"][0]["content"]["parts"][0]["text"]
    summary = json.loads(raw_text)

    if summary.get("category") not in CATEGORIES:
        summary["category"] = "Business & Law"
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

    sessions_payload = legiscan("getSessionList", legiscan_key, state="AR")
    raw_sessions = sessions_payload.get("sessions") or []
    session_iter = raw_sessions.values() if isinstance(raw_sessions, dict) else raw_sessions

    session_id = None
    for session in session_iter:
        if isinstance(session, dict) and str(session.get("year_start") or "").startswith("2027"):
            session_id = session.get("session_id")
            break

    if not session_id:
        print("2027 Arkansas session not active in LegiScan yet; keeping existing bills.json.")
        return

    master = legiscan("getMasterList", legiscan_key, state="AR", session_id=session_id)
    master_list = master.get("masterlist")
    if not isinstance(master_list, dict):
        raise RuntimeError("LegiScan did not return a masterlist dictionary")

    updated = []
    new_calls = 0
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

        # Pace requests slightly to stay well inside Gemini free-tier RPM limits
        if new_calls > 0:
            time.sleep(4)

        detail = legiscan("getBill", legiscan_key, id=metadata.get("bill_id"))
        bill = get_json_field(detail, "bill")
        summary = make_llm_summary(detail, metadata, llm_key)
        new_calls += 1

        raw_status = bill.get("status") if bill.get("status") is not None else metadata.get("status")
        status_name = STATUS_MAP.get(raw_status, str(raw_status or "Introduced"))

        record = {
            "bill_id": bill_id,
            "title": bill.get("title") or metadata.get("title") or bill_id,
            "category": summary["category"],
            "status": status_name,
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

    if not updated:
        print("No 2027 bills returned yet; keeping existing bills.json.")
        return

    atomic_write(updated)
    print(f"Synced {len(updated)} Arkansas bills to {DATA_PATH} ({new_calls} newly summarized)")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"fetch_bills.py failed: {error}", file=sys.stderr)
        raise