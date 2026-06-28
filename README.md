# Number Analyzer

Finds the largest raw & largest context-adjusted numbers in a given PDF.

The script extracts text and tables from the PDF, finds numeric values, and applies nearby unit guidance such as `million`, `billion`, or table labels like `(Dollars in Millions)`.

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Run

```bash
python find_largest_number.py FY25_Air_Force_Working_Capital_Fund.pdf
```

## Optional Flags

##### Print the top adjusted candidates found on a specific page:

```bash
python find_largest_number.py <PATH_TO_PDF> --page-number <PAGE_NUMBER>
```

##### Example - find top numeric candidates on Page 44 of given PDF
```bash
python find_largest_number.py FY25_Air_Force_Working_Capital_Fund.pdf --page-number 44
```

<br>

##### Print more numeric candidates for specific page:

```bash
python find_largest_number.py <PATH_TO_PDF> --page-number <PAGE_NUMBER> --limit <MAX_NUMBER_OF_CANDIDATES_TO_LIST>
```

##### Example - find top 100 numeric candidates on Page 66 of given PDF
```bash
python find_largest_number.py FY25_Air_Force_Working_Capital_Fund.pdf --page-number 66 --limit 100
```