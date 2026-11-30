## 2026-11-30 — Improve checker
**Prompt:** Make the Aerocom3 checker better; add no-level and exactly-one-year checks.
**Actions:**
- Added checks.py (level, timesteps, lat/lon, dim order, units attr), aggregated errors, JSON report, tests
- Fixed reader-init failure continuing with None
**Outcome:** Decisions: no loguru, fixed timestep counts, any lev/level fails.
