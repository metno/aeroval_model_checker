import numpy as np
import typer
from typing import Annotated
from pathlib import Path

from aeroval_model_checker.emep import (
    check_emep_file,
    check_emep_folder_consistency,
    find_emep_files,
    read_emep_variables,
)
from aeroval_model_checker.utils import (
    print_error,
    print_stage,
    print_success,
    print_summary,
    set_only_failures,
    filename_checker,
    print_debug,
    print_warning,
    init_pya,
    try_read,
    check_modeldata,
    write_report,
)

app = typer.Typer(help="Check model files before running them in pyaerocom.", no_args_is_help=True)


def check_filenames(
    model_files: list[Path], strict: bool, verbose: bool
) -> tuple[dict[str, list[str]], list[Path], list[str]]:
    """Check all file names without stopping at the first failure.

    Args:
        model_files: Files to check.
        strict: Passed to ``filename_checker``.
        verbose: Print each file name that is checked.

    Returns:
        Tuple (errors per file name, files with a usable name, variable names of those files).
    """
    file_errors: dict[str, list[str]] = {model.name: [] for model in model_files}
    valid_files: list[Path] = []
    file_vars: list[str] = []
    found_model = ""
    for model in model_files:
        if verbose:
            print_debug(f"Checking file {model.stem}")
        metadata, error = filename_checker(model.stem, strict)
        if error != "":
            file_errors[model.name].append(error)
        if metadata is None:
            continue
        valid_files.append(model)
        file_vars.append(metadata["poll"])
        found_model = found_model or metadata["model"]
        if found_model != metadata["model"]:
            file_errors[model.name].append(
                f"Found more than one model in folder: {found_model} and {metadata['model']}. Place in two different folders."
            )
    return file_errors, valid_files, file_vars


def read_all_variables(reader: object, file_vars: list[str], verbose: bool) -> int:
    """Try to read every variable of the files with pyaerocom, without stopping at failures.

    Args:
        reader: Initialised pyaerocom gridded reader.
        file_vars: Variable names found in the file names.
        verbose: Print each variable that is loaded.

    Returns:
        Number of variables that failed to read.
    """
    failures = 0
    for v in sorted(set(reader.vars_provided) & set(file_vars)):  # type: ignore[attr-defined]
        if verbose:
            print_debug(f"Trying to load {v}")
        _, error = try_read(reader, v, verbose)  # type: ignore[arg-type]
        if error != "":
            print_error(f"{v}: {error}")
            failures += 1
    return failures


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
    only_failures: Annotated[
        bool,
        typer.Option(
            "--only-failures",
            "-f",
            help="Only print errors, warnings and a final summary (all files are always checked)",
        ),
    ] = False,
):
    """Check aerocom3 model files (aerocom3_MODEL_VAR_LAYER_YEAR_FREQ.nc). All files are always checked."""
    set_only_failures(only_failures)
    print_stage("Looking for Models:")
    if not model_dir.is_dir():
        print_error("The given model dir is not a dir")
        raise typer.Exit(code=1)

    model_files = sorted(model_dir.glob("*.nc"))
    if len(model_files) == 0:
        print_error("Could not find any files in model dir")
        raise typer.Exit(code=1)
    print_success(f"Found {len(model_files)} files")

    print_stage("Checking Filenames:")
    file_errors, valid_files, file_vars = check_filenames(model_files, strict, verbose)
    for name, errors in file_errors.items():
        for error in errors:
            print_error(f"{name}: {error}")
    if not any(file_errors.values()):
        print_success("All Filenames Look Good!")

    # Read modelfiles with xarray (only files with a usable name)
    print_stage("Checking Model Files with Xarray")
    for model in valid_files:
        if verbose:
            print_debug(f"Checking file {model.stem}")
        errors = check_modeldata(model, strict)
        file_errors[model.name] += errors
        for error in errors:
            print_error(f"{model.name}: {error}")
    write_report(report_dir, model_dir, file_errors)
    n_failed = sum(1 for errors in file_errors.values() if errors)
    if n_failed:
        print_error(
            f"Check failed: {n_failed} of {len(model_files)} files have errors. Skipping the pyaerocom reader stage"
        )
        raise typer.Exit(code=1)
    print_success("Found no problems using xarray")

    # Initialize Pyaerocom
    print_stage("Trying to Initiate Pyaerocom Reader with model")
    reader, error = init_pya(model_dir)
    if error != "":
        print_error(f"Failed to initial pyaerocom reader due to error: {error}")
        raise typer.Exit(code=1)
    if verbose:
        print_debug(f"{reader}")
    print_success("Managed to initial Pyaerocom Reader")

    # Reading: try all variables, do not stop at the first failure
    print_stage("Trying to Read Model Data")
    read_failures = read_all_variables(reader, file_vars, verbose)
    if read_failures:
        print_error(f"Check failed: {read_failures} variables could not be read by pyaerocom")
        raise typer.Exit(code=1)
    print_summary("Everything worked! File is still not guaranteed to work, but the chances have increased")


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
    only_failures: Annotated[
        bool,
        typer.Option(
            "--only-failures",
            "-f",
            help="Only print errors, warnings and a final summary (all files are always checked)",
        ),
    ] = False,
    skip_read: Annotated[
        bool,
        typer.Option(
            "--skip-read",
            help="Skip the final stage that reads variables with pyaerocom (loads data, slow and memory hungry for big files)",
        ),
    ] = False,
):
    """Check EMEP MSC-W output (Base_{freq}.nc in year subfolders)."""
    set_only_failures(only_failures)
    print_stage("Looking for EMEP files:")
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

    print_stage("Checking EMEP files with xarray")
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
        print_stage("Trying to read variables with pyaerocom (ReadMscwCtm)")
        failures = read_emep_variables(model_dir, variables)
        file_errors.update(failures)
        for label, errors in failures.items():
            print_error(f"{label}: {errors[0]}")
    write_report(report_dir, model_dir, file_errors, warnings)
    if any(file_errors.values()):
        print_error("Check failed due to the above errors")
        raise typer.Exit(code=1)
    print_summary("Everything worked! Files are still not guaranteed to work, but the chances have increased")


if __name__ == "__main__":
    app()
