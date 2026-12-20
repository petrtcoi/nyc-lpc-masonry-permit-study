# Brooklyn LPC permit timelines for masonry work: research package

Brownstone Contractor Check. Published December 9, 2026.

Study page: https://brownstonecontractorcheck.com/guides/brooklyn-lpc-masonry-permit-timelines

This package holds everything needed to check or recompute the study: the saved city snapshot, the collection script, the rules used to classify work labels, the scripts that build and independently verify the tables, the result files, and the chart.

## Main result

Among permits issued in Brooklyn by the New York City Landmarks Preservation Commission (LPC) from January 2025 through November 2026, the median from recorded application receipt to issuance was 17 calendar days for 205 permits that listed only stone, brick, mortar, stucco, terra cotta or masonry coating work. It was 64 calendar days for 372 permits that also listed other work. The interval can include time before an application was deemed complete.

## Source

NYC Open Data, LPC Permit Application Information (`dpm2-m9mq`): https://data.cityofnewyork.us/Housing-Development/LPC-Permit-Application-Information/dpm2-m9mq

The city last updated the records on December 7, 2026 at 15:06:19 UTC. The snapshot was downloaded on December 8, 2026, finishing at 23:09:25 UTC. It contains all 132,637 rows from the five boroughs where the receipt or issue date falls on or after January 1, 2016.

## Files

| File | What it is |
| --- | --- |
| `source.csv.gz` | Saved city snapshot, selected public fields only. Its SHA-256 is recorded in the manifest. |
| `source-manifest.json` | Dataset, update time, collection time, filter, row counts, SHA-256 and every API query used. |
| `collect.py` | Downloads a fresh snapshot from the city API and writes the manifest. |
| `work-type-rules.json` | Issue window, permit types, masonry work labels, ignored label, compound labels that contain commas, truncation limit. |
| `build_cohort.py` | Builds the two CSV files and `data-profile.json` from the snapshot. |
| `verify_cohort.py` | Rebuilds every table independently in SQLite and compares it with the Python results. |
| `data-profile.json` | All counts, medians and P90 values reported on the study page. |
| `brooklyn-facade-masonry-permits.csv` | 577 Brooklyn permits in the masonry cohort. |
| `nyc-facade-masonry-permits.csv` | 1,770 permits in the masonry cohort citywide. |
| `make_chart.py` | Draws the chart from `data-profile.json` (needs `rsvg-convert` for the PNG). |
| `chart/` | The chart as PNG and SVG. |

The two CSV files are the same files offered for download on the study page, where they are named `brooklyn-masonry-permits.csv` and `nyc-masonry-permits.csv`.

## How to recompute

Python 3.9 or newer, standard library only. From this folder:

```sh
python3 build_cohort.py
python3 verify_cohort.py
```

`build_cohort.py` checks the snapshot against the SHA-256 in the manifest before it reads anything. `verify_cohort.py` prints a line for each table it confirmed. To start from current city data instead of the saved snapshot, run `python3 collect.py` first. The numbers will then reflect the city's latest update, not the published study.

## Method in brief

- **Unit.** One issued permit number, counted once.
- **Window.** Permits issued from January 1, 2025 through November 30, 2026.
- **Permit types.** Permit for Minor Work, Certificate of No Effect, Expedited Certificate of No Effect and Certificate of Appropriateness. No Expedited Certificate of No Effect matched the masonry labels.
- **Masonry cohort.** A permit qualifies if its work labels include at least one label listed in `work-type-rules.json` for stone, brick, mortar, stucco, terra cotta or masonry coating. `Reconstruction of Facades` is counted as a separate group and excluded from the main tables, including permits that also carry a masonry label.
- **Masonry only and mixed.** After removing the general label `Filing any work`, a permit is masonry only when every remaining label is in the masonry list. Otherwise it is mixed. Labels that contain commas are kept whole using the compound list in the rules file.
- **Days.** Calendar days between the recorded receipt date and the issue date. P90 is the value at position `ceil(0.9 × n)` in the sorted list. Groups with fewer than 20 permits are flagged as unreliable.
- **Truncation.** The city's `WorkTypes` field stops at 999 characters. Affected permits are flagged in the CSV files (8 in Brooklyn, 12 citywide).
- **Edits to source values.** In four historic district names, dash characters were replaced with commas in the CSV display field. The original spelling is in the snapshot.

## Limits

The clock starts at the date LPC recorded the application as received, not the date it was deemed complete, so the interval can include time for revisions and correspondence. The city Comptroller's audit of LPC permit processing measured from completeness in business days and reported an average of 4 business days for Certificates of No Effect and Permits for Minor Work (March 19, 2024 through June 30, 2025). Open applications are not included. The results describe issued permits and do not explain why some took longer.

## License and citation

The compilation, derived fields, scripts and chart are released under CC BY 4.0: https://creativecommons.org/licenses/by/4.0/

The underlying permit records come from NYC Open Data and follow the City's terms of use: https://www.nyc.gov/main/terms-of-use

Please cite: Brownstone Contractor Check. Brooklyn LPC permit timelines for masonry work. Published December 9, 2026. NYC Open Data updated December 7, 2026. https://brownstonecontractorcheck.com/guides/brooklyn-lpc-masonry-permit-timelines
