#!/usr/bin/env python3
"""Parse AWS invoice PDFs, or AWS "Invoice Available" email bodies, into JSON lines.

Usage:
  parse_invoice.py invoice2935024305.pdf [more.pdf ...]   # needs pdftotext (poppler-utils)
  parse_invoice.py --body --date 2026-12-01 < email.txt   # email body on stdin, Date header as --date

Each output line is one JSON object:
  {"invoice_id", "account_id", "billing_month", "invoice_date", "amount_usd", "amount_source", "missing"}
A field the input does not hold is null and named in "missing". Exit status 1 if any row
misses a field that aws.invoices requires; 2 on a usage error.
"""
import json
import re
import subprocess
import sys
from datetime import datetime

MONTH = r"(January|February|March|April|May|June|July|August|September|October|November|December)"


def _date(text):
    """'December 1 , 2026' or 'December 1, 2026' -> '2026-12-01'."""
    m = re.search(MONTH + r"\s+(\d{1,2})\s*,\s*(\d{4})", text or "")
    if not m:
        return None
    return datetime.strptime(f"{m[1]} {m[2]} {m[3]}", "%B %d %Y").date().isoformat()


def _billing_month(text):
    """'billing period November 1 - November 30 , 2026' -> '2026-11-01'."""
    m = re.search(r"billing period\s+" + MONTH + r"\s+\d{1,2}\s*-\s*" + MONTH +
                  r"\s+\d{1,2}\s*,\s*(\d{4})", text)
    if not m:
        return None
    year = int(m[3])
    if m[1] == "December" and m[2] == "January":  # period spans the new year
        year -= 1
    return datetime.strptime(f"{m[1]} 1 {year}", "%B %d %Y").date().isoformat()


def _money(s):
    return round(float(s.replace(",", "")), 2)


def parse_pdf(path):
    text = subprocess.run(["pdftotext", "-layout", path, "-"],
                          capture_output=True, text=True, check=True).stdout
    inv = re.search(r"Invoice Number:\s+(\d+)", text)
    # Anchor on the label. In -layout text the number starts a line a few lines below
    # "Account number:", with the right-hand column's text in between.
    acct = re.search(r"Account number:?[^\n]*\n(?:[^\n]*\n){0,4}?\s*(\d{12})\b", text, re.I)
    idate = re.search(r"Invoice Date:\s+(.+)", text)
    total = (re.search(r"Total for this invoice\s+(?:USD|\$)\s*([\d,]+\.\d{2})", text)
             or re.search(r"TOTAL AMOUNT DUE ON .*?(?:USD|\$)\s*([\d,]+\.\d{2})", text))
    return {
        "invoice_id": inv[1] if inv else None,
        "account_id": acct[1] if acct else None,
        "billing_month": _billing_month(text),
        "invoice_date": _date(idate[1]) if idate else None,
        "amount_usd": _money(total[1]) if total else None,
        "amount_source": "pdf_invoice",
        "file": path,
    }


def parse_body(text, invoice_date=None):
    # The amount is in the body only for accounts that pay by bank debit or card;
    # other accounts' bodies carry no amount, so read their PDF instead.
    amt = (re.search(r"debit your bank account for \$([\d,]+\.\d{2})", text)
           or re.search(r"charge your [\w ]*?card[\w ]*? for \$([\d,]+\.\d{2})", text, re.I))
    inv = re.search(r"Invoice ID:\s*(\d+)", text)
    acct = re.search(r"Account:\s*(\d{12})", text)
    return {
        "invoice_id": inv[1] if inv else None,
        "account_id": acct[1] if acct else None,
        "billing_month": _billing_month(text),
        "invoice_date": invoice_date,  # the email's Date header, passed with --date
        "amount_usd": _money(amt[1]) if amt else None,
        "amount_source": "email_body",
    }


REQUIRED = ("invoice_id", "account_id", "billing_month", "invoice_date", "amount_usd")


def main(argv):
    if argv[:1] == ["--body"]:
        if len(argv) != 3 or argv[1] != "--date" or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", argv[2]):
            print("usage: parse_invoice.py --body --date YYYY-MM-DD < email.txt", file=sys.stderr)
            return 2
        rows = [parse_body(sys.stdin.read(), argv[2])]
    elif any(a.startswith("-") for a in argv):
        print("unknown option; PDF mode takes only file paths", file=sys.stderr)
        return 2
    else:
        rows = [parse_pdf(p) for p in argv]
    if not rows:
        print(__doc__, file=sys.stderr)
        return 2
    for r in rows:
        r["missing"] = [k for k in REQUIRED if r[k] is None]
        print(json.dumps(r))
    # Every field is NOT NULL in aws.invoices: never hand back a row that would fail the insert.
    return 1 if any(r["missing"] for r in rows) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
