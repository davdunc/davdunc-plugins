# cloud-billing

Track what your cloud accounts cost, from the invoices the providers already email you.

## Skills

| Skill | Use when |
|-------|----------|
| **aws-invoices** | You want your AWS accounts and their monthly invoices in one place: which accounts exist, which addresses get their invoices, and what each one cost over a period. Finds the "Invoice Available" emails in Gmail, reads the amount from the email body or the attached PDF, and upserts accounts and invoices into a private `aws` schema in Supabase. Reruns are safe. |

## Installation

```bash
claude plugin install davdunc/davdunc-plugins --path cloud-billing

# Or copy the skill directly
cp -r cloud-billing/skills/aws-invoices ~/.claude/skills/
```

## Expectations

- Gmail and Supabase connectors. `pdftotext` (poppler-utils) to read PDF invoices.
- The schema (`skills/aws-invoices/references/schema.sql`) is created only after you say yes. It is not exposed to the Data API, and RLS is on with no policies, so only the SQL editor and the service role can read it.
- Existing invoice rows are never overwritten without showing you the old and new amounts.

## Standalone parser

```bash
python3 skills/aws-invoices/scripts/parse_invoice.py invoice*.pdf   # one JSON line per invoice
python3 skills/aws-invoices/scripts/parse_invoice.py --body < email.txt
```

## License

MIT
