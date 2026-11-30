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

```
aeroval_model_checker <folder with model files> [-v] [-s]
```

- `-v` for verbose output
- `--report-dir PATH` folder for the JSON report
- `-s` for stricter check. Might tell you that some variables are not supported. Variables with vmr(...) and conc(...) might be added to pyaerocom later, but might give error now

