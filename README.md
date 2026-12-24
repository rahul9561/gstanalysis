# GST Analysis Engine

Reads **GSTR-3B return PDFs** downloaded from the GST portal and produces one analysis per GSTIN in
**JSON, PDF and Excel**.

Put in one return or several years of returns. The engine joins them in date order, checks the figures against
each other and reports turnover, tax, input tax credit (ITC), cash payment and filing record.

Everything runs on your own machine. No return data is sent anywhere.

## Quick start

Needs Python 3.10 or newer.

```powershell
python -m pip install -r requirements.txt
```

```powershell
python -m gst_analysis_engine input --out output
```

This reads every PDF in `input/` and writes three files to `output/`:

| File | Use it for |
|---|---|
| `GST_Analysis_<GSTIN>.json` | Your own software, API or database |
| `GST_Analysis_<GSTIN>.pdf` | Reading, sharing and printing |
| `GST_Analysis_<GSTIN>.xlsx` | Working with the figures (totals are live formulas) |

If the folder has returns of several GSTINs, each GSTIN gets its own three files.

### Command options

```powershell
python -m gst_analysis_engine april.pdf may.pdf --out reports --formats json,excel --password "secret"
```

| Option | Meaning | Default |
|---|---|---|
| files or folders | What to analyse | `input` |
| `-o`, `--out` | Output folder | `output` |
| `-f`, `--formats` | Any of `json,pdf,excel` | all three |
| `-p`, `--password` | Password of protected PDFs | none |

The exit code is `0` when every file was analysed and `1` when any file failed. Files that fail are listed with
the reason, and the remaining files are still analysed.

## Web pages (Django)

```powershell
python manage.py runserver
```

Open http://127.0.0.1:8000/ and upload returns, or press **Analyse input folder** to use the PDFs in `input/`.
The result page shows the analysis and has PDF, Excel and JSON downloads. No database or `migrate` is needed;
results stay in memory for one hour and are lost when the server restarts.

| Address | Use |
|---|---|
| `GET /` | Upload form and input folder |
| `POST /analyse/` | Form target; goes to `/results/<id>/` |
| `POST /api/analyse/` | API: send `files` (and `password`), get `{"results": [...], "errors": [...]}` |
| `POST /api/analyse/?format=pdf` | API: get the PDF report (`excel` for Excel); one GSTIN only |

```powershell
curl.exe -F "files=@june.pdf" -F "files=@september.pdf" http://127.0.0.1:8000/api/analyse/
```

There is no login, so keep it on your own machine. Before hosting it, add a login and set `DJANGO_DEBUG=0`,
`DJANGO_SECRET_KEY` and `DJANGO_ALLOWED_HOSTS`.

## Use it in another project

### Python

Install it into that project's environment (use your own path):

```powershell
python -m pip install D:\beruejsontopdf\gstananysis
```

```python
from gst_analysis_engine import GSTAnalyzer, GSTAnalysisError

try:
    result = GSTAnalyzer().analyze(["june.pdf", "september.pdf"])
except GSTAnalysisError as exc:
    print(exc.code, exc)              # message is safe to show to users
else:
    print(result.status)              # VERIFIED or REQUIRES_REVIEW
    data = result.to_dict()           # plain dict, ready for json / a database
    print(data["summary"]["total_outward_supplies"])
    result.save("output")             # JSON + PDF + Excel
```

`analyze()` accepts a folder, a file path, PDF bytes, an open binary file, or a list of these.

| Call | Gives |
|---|---|
| `GSTAnalyzer(password=None)` | Analyser; the password is used for protected PDFs |
| `.analyze(sources)` | One result. Raises an error if a file fails or the GSTINs differ |
| `.analyze_all(sources)` | `.results` (one per GSTIN) and `.errors` (files that failed) |
| `result.to_dict()` / `to_json(path=None)` | Data |
| `result.to_pdf(path=None, logo=...)` | PDF bytes. `logo="my.png"` uses your logo, `logo=None` removes it |
| `result.to_excel(path=None)` | Excel bytes |
| `result.save(folder, formats=("json", "pdf", "excel"), name=None)` | Writes files, returns their paths |

### Django upload view

```python
from django.http import HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from gst_analysis_engine import GSTAnalyzer, GSTAnalysisError

@csrf_exempt  # API endpoint (Postman, scripts, other servers); drop this if a Django form posts here
@require_POST
def analyse_gst(request):
    try:
        result = GSTAnalyzer().analyze(request.FILES.getlist("files"))
    except GSTAnalysisError as exc:
        return JsonResponse({"code": exc.code, "message": str(exc)}, status=400)
    if request.GET.get("format") == "pdf":
        return HttpResponse(result.to_pdf(), content_type="application/pdf")
    return JsonResponse(result.to_dict())
```

Add your own login check and upload size limit, because returns are confidential.

### Node.js, PHP, Java or anything else

Run the command and read the JSON file:

```js
const { execFileSync } = require("node:child_process");
const { readdirSync, readFileSync } = require("node:fs");

execFileSync("python", ["-m", "gst_analysis_engine", "input", "--out", "output", "--formats", "json"]);
for (const file of readdirSync("output").filter((f) => f.endsWith(".json"))) {
  const data = JSON.parse(readFileSync(`output/${file}`, "utf8"));
  console.log(data.taxpayer.gstin, data.status, data.summary.total_outward_supplies);
}
```

## What the analysis contains

| JSON key | Contents |
|---|---|
| `status` | `VERIFIED`: every needed row was read and every check passed. `REQUIRES_REVIEW`: see `checks` and `warnings` |
| `taxpayer` | GSTIN, PAN, names, state, constitution (from the PAN) |
| `coverage` | First and last date, months covered, missing months |
| `summary` | Totals for all periods: supplies, output tax, ITC, cash, interest, late fee, filing record |
| `financial_years` | The same totals for each financial year |
| `periods` | The same figures for each return, with growth, due date and delay |
| `observations` | Findings in plain language, with a level (`HIGH`, `MEDIUM`, `LOW`, `POSITIVE`, `INFO`) |
| `checks` | Each reconciliation check with its result and difference |
| `returns` | Every amount as printed in each return. `null` means the form prints "-" |
| `warnings`, `notes` | Reading problems, and how the figures are worked out |

Amounts are in rupees. Fields ending in `_pct` are percentages. Dates are `YYYY-MM-DD`.

### Checks made on every return

- Net ITC = ITC available less ITC reversed (Table 4)
- Tax payable in Table 6.1 = tax on supplies in Table 3.1, for normal and reverse charge
- Net tax payable = paid by ITC + paid in cash
- Central tax = State/UT tax
- Inter-state supplies in 3.2 are not more than 3.1(a)
- Month-wise liability breakup = total tax payable
- GSTIN check digit, and ARN matching the state and period

Tables 3.1 and 4 are in paise and Table 6.1 is in whole rupees, so differences up to ₹1 are allowed there.

## Testing

Run the automated tests:

```powershell
python -m pytest
```

The tests draw made-up GSTR-3B PDFs, so they need no real data. They cover reading, totals, late filing, missing
months, wrong figures, passwords, bad files and all three outputs. Any `GSTR3B_*.pdf` in `input/` is also
tested and must reconcile fully.

To check a result by hand:

1. Put your GSTR-3B PDFs in `input/` and run the quick start command.
2. Confirm the command prints `[VERIFIED]`.
3. Open the Excel file, sheet **GSTR-3B data**, and compare it with the PDF return. Every amount on the form is there.
4. Open the sheet **Checks** for the result of each check.

## Limits

- **Only GSTR-3B is supported.** GSTR-1, GSTR-2A/2B and GSTR-9 are refused with `UNSUPPORTED_DOCUMENT`.
- **Scanned PDFs are refused** with `SCANNED_PDF`. Use the PDF downloaded from the portal.
- It was tested on three real quarterly returns for FY 2025-26. Monthly returns, Table 3.1.1 and the older
  Table 6.1 layout were tested only on made-up PDFs. If a real one shows `REQUIRES_REVIEW`, read its `warnings`.
- Due dates are the standard ones. If CBIC extended a date, the return may be shown as late when it was not.
- GSTR-3B does not show the opening credit balance, so the report cannot give the credit ledger balance.
- The report is an automated reading of returns. It is not tax advice, a credit score or a lending decision.

| Error code | What to do |
|---|---|
| `NO_INPUT` | The path is wrong or the folder has no PDFs |
| `INVALID_PDF` | The file is damaged or not a PDF; download it again |
| `PASSWORD_REQUIRED` | Give the right password with `--password` |
| `SCANNED_PDF` | Use the original PDF from the portal |
| `UNSUPPORTED_DOCUMENT` | The file is not a GSTR-3B |
| `PARSE_ERROR` | The GSTIN or tax period could not be read |
| `MIXED_GSTIN` | Use `analyze_all()` for several GSTINs |

## Project layout

```
gst_analysis_engine/
  parser.py       reads the PDF tables
  analysis.py     totals, checks and observations
  pipeline.py     GSTAnalyzer and the result object
  reference.py    states, due dates, GSTIN rules
  reports/        Excel and PDF writers, fonts and logo
gst_site/         Django settings
gst_web/          Django pages and API
tests/            automated tests
input/  output/   your files (kept out of git)
```

To change the limits used for observations, edit the constants at the top of `analysis.py`. To change report
colours, edit the top of `reports/pdf.py`.
