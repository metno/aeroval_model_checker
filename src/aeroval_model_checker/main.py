import numpy as np
import typer
from typing import Annotated
from pathlib import Path
from rich import print
import pyaerocom as pya

from aeroval_model_checker.emep import (
    check_emep_file,
    check_emep_folder_consistency,
    find_emep_files,
    read_emep_variables,
)
from aeroval_model_checker.utils import (
    print_error,
    print_success,
    filename_checker,
    print_debug,
    print_warning,
    init_pya,
    try_read,
    check_modeldata,
    write_report,
)

app = typer.Typer(help="Check model files before running them in pyaerocom.", no_args_is_help=True)


@app.command()
def aerocom(
    model_dir: Annotated[
        Path,
        typer.Argument(
            help="Path to folder where you have the model. Only one model id per folder, but can have many years and pollutants",
        ),
    ],
    verbose: Annotated[
        bool,
        typer.Option(
            "--verbose",
            "-v",
            help="If verbose, more info about what the model files contain is printed",
        ),
    ] = False,
    strict: Annotated[
        bool,
        typer.Option(
            "--strict",
            "-s",
            help="If strict everything will be check, even things that might be okay...",
        ),
    ] = False,
    report_dir: Annotated[
        Path,
        typer.Option(
            "--report-dir",
            help="Folder where a UTC-timestamped JSON report of the per-file xarray check results is written",
        ),
    ] = Path("reports"),
):
    """Check aerocom3 model files (aerocom3_MODEL_VAR_LAYER_YEAR_FREQ.nc)."""
    success = True
    # Checking model directory
    print(":recycling_symbol: Looking for Models:")
    if not model_dir.is_dir():
        print_error("The given model dir is not a dir")
        return

    model_files = list(model_dir.glob("*.nc"))

    if len(list(model_files)) == 0:
        print_error("Could not find any files in model dir")
        return

    print_success(f"Found {len(list(model_files))} files")

    # Checking of filenames
    found_model = ""
    file_vars = []
    print(":recycling_symbol: Checking Filenames:")
    for model in model_files:
        if verbose:
            print_debug(f"Checking file {model.stem}")
        metadata, error = filename_checker(model.stem, strict)
        if error != "":
            print_error(error)
            success = False
            if strict:
                return

        file_vars.append(metadata["poll"])

        if found_model == "":
            found_model = metadata["model"]

        if found_model != metadata["model"]:
            print_error(
                f"Found more than one model in folder: {found_model} and {metadata['model']}. Place in two different folders."
            )
            success = False
            if strict:
                return

    if not success:
        print_error("Check failed due to the above errors")
        return

    print_success("All Filenames Look Good!")

    # Read modelfiles with xarray
    print(":recycling_symbol: Checking Model Files with Xarray")
    file_errors: dict[str, list[str]] = {}
    for model in model_files:
        if verbose:
            print_debug(f"Checking file {model.stem}")

        errors = check_modeldata(model, strict)
        file_errors[model.name] = errors

        for error in errors:
            print_error(f"{model.name}: {error}")
            success = False
        if errors and strict:
            break
    write_report(report_dir, model_dir, file_errors)
    if not success:
        print_error("Check failed due to the above errors")
        return

    print_success("Found no problems using xarray")
    # Initialize Pyaerocom
    print(":recycling_symbol: Trying to Initiate Pyaerocom Reader with model")

    reader, error = init_pya(model_dir)

    if error != "":
        print_error(f"Failed to initial pyaerocom reader due to error: {error}")
        return

    if verbose:
        print_debug(f"{reader}")
    print_success("Managed to initial Pyaerocom Reader")

    # Reading
    print(":recycling_symbol: Trying to Read Model Data")
    reader_vars = reader.vars_provided

    intersect_vars = set(reader_vars) & set(file_vars)

    for v in intersect_vars:
        if verbose:
            print_debug(f"Trying to load {v}")

        data, error = try_read(reader, v, verbose)

        if error != "":
            print_error(error)
            success = False
            if strict:
                return
    if not success:
        print_error("Check failed due to the above errors")
        return

    print_success(
        "Everything worked! File is still not guaranteed to work, but the chances have increased :fireworks:"
    )


@app.command()
def emep(
    model_dir: Annotated[
        Path,
        typer.Argument(
            help="Folder with one subfolder per year (e.g. 2019/) containing Base_(hour|day|month|fullrun).nc",
        ),
    ],
    verbose: Annotated[
        bool,
        typer.Option("--verbose", "-v", help="Print more info about each file"),
    ] = False,
    report_dir: Annotated[
        Path,
        typer.Option(
            "--report-dir",
            help="Folder where a UTC-timestamped JSON report of the check results is written",
        ),
    ] = Path("reports"),
    skip_read: Annotated[
        bool,
        typer.Option(
            "--skip-read",
            help="Skip the final stage that reads variables with pyaerocom (loads data, slow and memory hungry for big files)",
        ),
    ] = False,
):
    """Check EMEP MSC-W output (Base_{freq}.nc in year subfolders)."""
    print(":recycling_symbol: Looking for EMEP files:")
    files_per_folder, warnings, errors = find_emep_files(model_dir)
    for warning in warnings:
        print_warning(warning)
    if errors:
        for error in errors:
            print_error(error)
        write_report(report_dir, model_dir, {"files": errors}, warnings)
        raise typer.Exit(code=1)
    n_files = sum(len(f) for f in files_per_folder.values())
    print_success(f"Found {n_files} files in {len(files_per_folder)} year folders")

    print(":recycling_symbol: Checking EMEP files with xarray")
    file_errors: dict[str, list[str]] = {}
    grids: dict[Path, tuple[np.ndarray, np.ndarray] | None] = {}
    variables: dict[Path, list[str]] = {}
    for path in (p for files in files_per_folder.values() for p in files):
        label = f"{path.parent.name}/{path.name}"
        if verbose:
            print_debug(f"Checking file {label}")
        errors, file_warnings, variables[path], grids[path] = check_emep_file(path)
        file_errors[label] = errors
        for warning in file_warnings:
            print_warning(f"{label}: {warning}")
            warnings.append(f"{label}: {warning}")
        for error in errors:
            print_error(f"{label}: {error}")

    for label, errors in check_emep_folder_consistency(files_per_folder, grids, variables).items():
        file_errors[label] = errors
        for error in errors:
            print_error(f"{label}: {error}")

    if any(file_errors.values()):
        write_report(report_dir, model_dir, file_errors, warnings)
        print_error("Check failed due to the above errors")
        raise typer.Exit(code=1)
    print_success("Found no problems using xarray")

    if not skip_read:
        print(":recycling_symbol: Trying to read variables with pyaerocom (ReadMscwCtm)")
        failures = read_emep_variables(model_dir, variables)
        file_errors.update(failures)
        for label, errors in failures.items():
            print_error(f"{label}: {errors[0]}")
    write_report(report_dir, model_dir, file_errors, warnings)
    if any(file_errors.values()):
        print_error("Check failed due to the above errors")
        raise typer.Exit(code=1)
    print_success("Everything worked! Files are still not guaranteed to work, but the chances have increased")


if __name__ == "__main__":
    app()
