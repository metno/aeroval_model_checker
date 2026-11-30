## 2026-11-30 — Improve checker
**Prompt:** Make the Aerocom3 checker better; add no-level and exactly-one-year checks.
**Actions:**
- Added checks.py (level, timesteps, lat/lon, dim order, units attr), aggregated errors, JSON report, tests
- Fixed reader-init failure continuing with None
**Outcome:** Decisions: no loguru, fixed timestep counts, any lev/level fails.

## 2026-11-30 — EMEP checker
**Prompt:** Add a checker for EMEP files (pyaerocom ReadMscwCtm), selectable from the CLI.
**Actions:**
- CLI now has sub-commands `aerocom` and `emep`; added emep.py, emep_checks.py, tests/test_emep.py
- Decisions: year subfolders only, extra files warn, selected checks, test on synthetic data
**Outcome:** EMEP checker works on synthetic and one real file; big real files not testable (permissions).

## 2026-11-30 — EMEP real data and timestep rules
**Prompt:** Test on EMEP_plus_spores (2012-2022); fewer steps than a full year should only warn.
**Actions:**
- Real run found leap years 2012/2020 (366 steps) and short 2016/2021 (364) flagged by fixed counts
- EMEP: leap-aware max, too many steps or wrong year = error, fewer = warning; weekly dropped
**Outcome:** Rules changed for EMEP; aerocom leap-year handling still open.

## 2026-11-30 — Check all files, --only-failures
**Prompt:** aerocom command crashed on one bad file name; check all files and add a flag to print only failures.
**Actions:**
- Fixed TypeError (metadata None); all files always checked; strict no longer stops early; exit code 1 on failure
- Added -f/--only-failures for aerocom and emep; regression test
**Outcome:** Real MONARCH folder: 3 of 31 files fail (2 without frequency, 1 unit ppb).
