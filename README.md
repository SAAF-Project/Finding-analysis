# Finding-analysis
The AuditRepAnalysis agent automates previous audit report reviews by analyzing historical findings and scoring their relevance to current audit objectives. It filters key issues for follow-up and drafts new findings with risk scores, supporting auditors preparing for engagements.

## Input

- Historical audit documents: PDF, PPTX, XLSX, DOCX or images, uploaded in the browser or fetched from a SharePoint folder.
- Optional: the engagement letter of the current audit (PDF or DOCX) and free-text keywords to focus the analysis.
- A lookback period of 1–10 years.
- An Anthropic API key.

## Output

A Dutch-language overview, shown in the browser and downloadable as HTML, Word and PDF:

- relevant historical findings, each with source file, year, why it is relevant now, and a priority (Hoog / Middel / Laag);
- additional points of attention for the auditor;
- a short summary.

The overview is an AI-generated planning aid. It needs review by the auditor before use.

## How to run

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # optional: set ANTHROPIC_API_KEY, or enter the key in the UI
python app.py
```

Open http://localhost:5000 with synthetic documents. The application uses the Flask development server without sign-in. Keep this demo on your own machine.

## Data handling and review

The current prototype sends extracted document content and the analysis context to the Anthropic Messages API. Uploaded files remain in the local `uploads/` directory until you remove them. SharePoint imports are optional. Confirm processing region and retention for your account before considering any use beyond the synthetic demo.

The parser caps the amount of material it reads. Scanned PDFs require OCR before the current parser can use their text. Treat the output as a planning draft and verify each proposed finding against the source before use.

## Stewardship

The contributor named in [AUDIT-CRITERIA.md](AUDIT-CRITERIA.md) and the [current temporary SAAF code owners](.github/CODEOWNERS) are recorded separately. A licence decision remains open.

## Audit criteria

See [AUDIT-CRITERIA.md](AUDIT-CRITERIA.md) for the control objectives, acceptance criteria and known limits of this agent.
