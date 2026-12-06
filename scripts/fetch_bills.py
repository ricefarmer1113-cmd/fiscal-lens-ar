#!/usr/bin/env python3
import base64
import html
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
    "gemini-3.5-flash-lite:generateContent"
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
RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}
SUMMARY_KEYS = ("what_it_does", "supporters_argue", "critics_argue", "fiscal_note")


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


def decode_bill_text(legiscan_key, bill):
    texts = bill.get("texts")
    if not isinstance(texts, list) or not texts:
        return ""
    first_doc = texts[0] if isinstance(texts[0], dict) else {}
    doc_id = first_doc.get("doc_id")
    if not doc_id:
        return ""
    try:
        doc_payload = legiscan("getBillText", legiscan_key, id=doc_id)
        doc_obj = get_json_field(doc_payload, "text")
        encoded = doc_obj.get("doc")
        if not encoded:
            return ""
        return base64.b64decode(encoded).decode("utf-8", errors="ignore")
    except Exception:
        return ""


def _build_summary_prompt(bill_id, clean_title, clean_description, bill_text_excerpt):
    return f"""You write accurate, nonpartisan legislative summaries.
Generate neutral Arkansas bill metadata grounded only in the supplied text.
Use single quotes (') instead of double quotes (") inside text fields so JSON stays valid.

Bill Number: {bill_id}
Title: {clean_title}
Description: {clean_description}
Bill Text Excerpt: {bill_text_excerpt}

Return strict JSON with exactly these keys:
- category: one of Taxes & Economy, Education, Healthcare, Tech & Energy, Business & Law
- what_it_does: exactly 2 neutral factual sentences
- supporters_argue: 1-2 neutral sentences summarizing likely or stated support arguments
- critics_argue: 1-2 neutral sentences summarizing likely or stated objections
- fiscal_note: official dollar impact text, or "No fiscal note filed"

Do not invent fiscal amounts or positions. If support or opposition arguments are not supplied, describe general tradeoffs neutrally rather than attributing claims to named groups."""


def _fallback_summary(bill_id, clean_title, clean_description):
    return {
        "category": "Business & Law",
        "what_it_does": f"{clean_title}. {clean_description}".strip()[:400] or f"Arkansas bill {bill_id}.",
        "supporters_argue": "Supporters emphasize the stated policy goals of the proposed measure.",
        "critics_argue": "Critics may raise questions about scope, compliance, or fiscal effects.",
        "fiscal_note": "No fiscal note filed",
    }


def _call_gemini_with_retry(prompt, llm_key, bill_id, max_attempts=4):
    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.1,
            "responseMimeType": "application/json",
            "responseSchema": {
                "type": "OBJECT",
                "required": ["category", *SUMMARY_KEYS],
                "properties": {
                    "category": {"type": "STRING", "enum": sorted(CATEGORIES)},
                    "what_it_does": {"type": "STRING"},
                    "supporters_argue": {"type": "STRING"},
                    "critics_argue": {"type": "STRING"},
                    "fiscal_note": {"type": "STRING"},
                },
            },
        },
    }
    headers = {
        "x-goog-api-key": llm_key,
        "Content-Type": "application/json",
    }

    for attempt in range(1, max_attempts + 1):
        try:
            response = requests.post(GEMINI_API_URL, headers=headers, json=body, timeout=45)
            if response.status_code in RETRYABLE_STATUS_CODES and attempt < max_attempts:
                wait_s = 2 ** attempt
                print(
                    f"Retryable HTTP {response.status_code} for {bill_id} "
                    f"(attempt {attempt}/{max_attempts}); sleeping {wait_s}s...",
                    file=sys.stderr,
                )
                time.sleep(wait_s)
                continue
            response.raise_for_status()
            return response.json()
        except requests.RequestException as exc:
            if attempt == max_attempts:
                raise
            wait_s = 2 ** attempt
            print(
                f"Request error for {bill_id} ({exc}); sleeping {wait_s}s...",
                file=sys.stderr,
            )
            time.sleep(wait_s)

    raise RuntimeError("Exhausted Gemini retries")


def _extract_summary_dict(payload):
    if not isinstance(payload, dict):
        raise ValueError("Invalid Gemini payload")
    candidates = payload.get("candidates") or []
    parts = ((candidates[0].get("content") or {}).get("parts") or []) if candidates else []
    raw_text = str((parts[0].get("text") if parts else "") or "").strip()

    if raw_text.startswith("```"):
        lines = raw_text.splitlines()[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        raw_text = "\n".join(lines).strip()

    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError:
        start, end = raw_text.find("{"), raw_text.rfind("}")
        if start == -1 or end <= start:
            raise
        repaired = (
            raw_text[start : end + 1]
            .replace("\u201c", "'")
            .replace("\u201d", "'")
            .replace("\u2018", "'")
            .replace("\u2019", "'")
        )
        parsed = json.loads(repaired)

    if not isinstance(parsed, dict):
        raise ValueError("Summary JSON is not an object")
    return parsed


def make_llm_summary(bill_payload, bill_metadata, bill_id, llm_key, legiscan_key=None, include_text=False):
    bill = get_json_field(bill_payload, "bill")
    clean_title = html.unescape(str(bill.get("title") or bill_metadata.get("title") or bill_id))
    clean_description = html.unescape(
        str(bill.get("description") or bill_metadata.get("description") or "")
    )
    fallback = _fallback_summary(bill_id, clean_title, clean_description)

    bill_text_excerpt = decode_bill_text(legiscan_key, bill)[:12000] if (include_text and legiscan_key) else ""
    prompt = _build_summary_prompt(bill_id, clean_title, clean_description, bill_text_excerpt)

    try:
        raw_payload = _call_gemini_with_retry(prompt, llm_key, bill_id)
        summary = _extract_summary_dict(raw_payload)
    except Exception as exc:
        print(f"Warning: summary fallback used for {bill_id} ({exc})", file=sys.stderr)
        return fallback

    category = summary.get("category")
    result = {"category": category if category in CATEGORIES else fallback["category"]}
    for key in SUMMARY_KEYS:
        val = summary.get(key)
        result[key] = val.strip() if isinstance(val, str) and val.strip() else fallback[key]
    return result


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
    include_text = os.environ.get("FETCH_BILL_TEXT", "").lower() in {"1", "true", "yes"}

    existing = json.loads(DATA_PATH.read_text(encoding="utf-8")) if DATA_PATH.exists() else []
    existing_by_id = {bill["bill_id"]: bill for bill in existing if bill.get("bill_id")}

    sessions_payload = legiscan("getSessionList", legiscan_key, state="AR")
    raw_sessions = sessions_payload.get("sessions") or []
    session_iter = raw_sessions.values() if isinstance(raw_sessions, dict) else raw_sessions

    session_id = next(
        (
            session.get("session_id")
            for session in session_iter
            if isinstance(session, dict) and str(session.get("year_start") or "").startswith("2027")
        ),
        None,
    )

    if not session_id:
        print("2027 Arkansas session not active in LegiScan yet; keeping existing bills.json.")
        return

    master = legiscan("getMasterList", legiscan_key, id=session_id)
    master_list = master.get("masterlist")
    if not isinstance(master_list, dict):
        raise RuntimeError("LegiScan did not return a masterlist dictionary")

    updated = []
    new_calls = 0
    for _, metadata in master_list.items():
        if not isinstance(metadata, dict):
            continue
        bill_id = metadata.get("number")
        if not bill_id:
            continue

        change_hash = metadata.get("change_hash")
        last_action_date = (metadata.get("last_action_date") or "")[:10]
        previous = existing_by_id.get(bill_id)

        if previous and previous.get("change_hash") == change_hash and previous.get("last_action_date") == last_action_date:
            updated.append(previous)
            continue

        if new_calls > 0:
            time.sleep(4)

        detail = legiscan("getBill", legiscan_key, id=metadata.get("bill_id"))
        bill = get_json_field(detail, "bill")
        summary = make_llm_summary(
            detail,
            metadata,
            bill_id,
            llm_key,
            legiscan_key=legiscan_key,
            include_text=include_text,
        )
        new_calls += 1

        raw_status = bill.get("status") if bill.get("status") is not None else metadata.get("status")
        status_name = STATUS_MAP.get(raw_status, str(raw_status or "Introduced"))
        clean_title = html.unescape(str(bill.get("title") or metadata.get("title") or bill_id))

        updated.append({
            "bill_id": bill_id,
            "title": clean_title,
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
        })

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