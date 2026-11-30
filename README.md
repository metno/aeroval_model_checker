# aeroval_model_checker

Small tool for checking aerocom3 model data. Does not guarantee 100% that model files will work in pyaerocom, but it is a start...

The checker is run on a folder containing the model files, and checks if

1. The file names have the correct format
2. If the files can be read by xarray, and if they contain the correct dimentions
3. Checks if the varibale names in the files and in the file names match
4. Check if the files can be read by pyAerocom

Checks on each file (metadata only, no data values are loaded):

- no `lev`/`level` dimension, coordinate or variable (single level only)
- exactly one year: 365 daily / 8760 hourly / 12 monthly timesteps (fixed, also in leap years), all in the year of the file name, strictly increasing
- 1-D lat/lon coordinates, in range and strictly monotonic; variable dimensions ordered (time, lat, lon)
- variable has a `units` attribute convertible to the pyaerocom standard unit

All errors per file are reported, and a UTC-timestamped JSON report is written to `--report-dir` (default `reports/`).
## Requirements

Python >= 3.11
## Installation

```
pip install git+https://github.com/metno/aeroval_model_checker
```

## Usage

Two sub-commands select the file type to check: `aerocom` (aerocom3 files) and `emep` (EMEP MSC-W output).


```
aeroval_model_checker aerocom <folder with model files> [-v] [-s] [--report-dir PATH]
aeroval_model_checker emep <folder with year subfolders> [-v] [--skip-read] [--report-dir PATH]
```

- `-v` for verbose output
- `--report-dir PATH` folder for the JSON report
- `-f` / `--only-failures` print only errors, warnings and a final summary (all files are always checked, never stops at the first failing file; exit code 1 on any failure). Available for both `aerocom` and `emep`
- `-s` for stricter check. Might tell you that some variables are not supported. Variables with vmr(...) and conc(...) might be added to pyaerocom later, but might give error now


### EMEP checks

`emep` expects a folder with one subfolder per year (e.g. `2019/`) containing `Base_(hour|day|month|fullrun).nc` (same rules as pyaerocom's `ReadMscwCtm`). Other files are ignored with a warning. Checks:

- time axis decodable, strictly increasing, all timestamps in the year of the year folder (a stamp exactly at the next year's Jan 1 00:00:00 is allowed with a big warning), and not more than a full year of steps (leap-year aware: e.g. 365/366 day, 8760/8784 hour, 12 month, 1 fullrun). Fewer steps than a full year only gives a warning. Weekly files are not supported and are ignored with a warning
- every data variable has time and lat/lon dims (or a `grid_mapping`) and a `units` attribute (may be empty only for `AOD*`/`AbsCoef*`)
- at least one variable is supported by pyaerocom (`emep_variables.toml`)
- all files of one year share the same grid
- pyaerocom `ReadMscwCtm` initialises and reads the first mapped variable of each file variable (`--skip-read` to skip; this loads data, so it is slow/memory hungry for big files)
