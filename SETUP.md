# Run Clinical Cohort Explorer

Install Python 3.11 or newer. Put the four organizer-provided CSVs in one folder. The app uses the Python standard library and SQLite.

From the repository folder, run this in PowerShell or another terminal with Python on its path.

```powershell
python run_cohort.py --data-dir ./coherent-clinical-data-csv --serve
```

Replace `./coherent-clinical-data-csv` with the path to your data folder when needed. After the warehouse builds, open `http://127.0.0.1:8765`. The reference query returns **66 unique patients** on the organizer-provided dataset.

To run the reproducible bad-input checks, use:

```powershell
python run_cohort.py --demo
```

To reopen the interface with an existing warehouse, use `python run_cohort.py --reuse --serve`. Keep the source CSVs and the generated `.clinical/` directory local.
