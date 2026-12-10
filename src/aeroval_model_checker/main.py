import contextlib
import tempfile
from collections.abc import Iterator, Sequence
from pathlib import Path, PurePath, PurePosixPath
from typing import Annotated

import numpy as np
import s3fs
import typer

from aeroval_model_checker.cmip7 import (
    check_cmip7_file,
    find_cmip7_files,
    find_cmip7_stores,
    mapped_variables,
    pyaerocom_has_cmip7,
    read_cmip7_variables,
)
from aeroval_model_checker.cmip7_checks import (
    Cmip7Name,
    check_any_mapped_variable,
    check_cmip7_grids,
    check_cmip7_simulations,
    check_cmip7_streams,
)
from aeroval_model_checker.detect import (
    classify_names,
    collect_local_names,
    collect_remote_names,
)
from aeroval_model_checker.emep import (
    check_emep_file,
    check_emep_folder_consistency,
    find_emep_files,
    find_emep_stores,
    read_emep_variables,
)
from aeroval_model_checker.remote import (
    ENV_FILE,
    RemoteSource,
    check_store,
    get_filesystem,
    init_remote_reader,
    is_remote,
    list_stores,
    load_settings,
    parse_remote_source,
    pyaerocom_supports_buckets,
    s3_environment,
)
from aeroval_model_checker.utils import (
    check_modeldata,
    filename_checker,
    init_pya,
    print_debug,
    print_error,
    print_stage,
    print_success,
    print_summary,
    print_warning,
    set_only_failures,
    try_read,
    write_report,
)

app = typer.Typer(
    help="Check model files before running them in pyaerocom.", no_args_is_help=True
)


@contextlib.contextmanager
def reader_dir(path: Path) -> Iterator[Path]:
    """Yield a folder for ``ReadGridded``; for a single file, a temporary folder holding only a symlink to it.

    Args:
        path: Folder with model files, or one model file.

    Yields:
        Folder that pyaerocom should scan.
    """
    if path.is_dir():
        yield path
        return
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / path.name).symlink_to(path.resolve())
        yield Path(tmp)


def check_filenames(
    model_files: Sequence[PurePath],
    strict: bool,
    verbose: bool,
    allow_multiple_models: bool = False,
) -> tuple[dict[str, list[str]], list[PurePath], list[str]]:
    """Check all file names without stopping at the first failure.

    Args:
        model_files: Files (or remote store paths) to check.
        strict: Passed to ``filename_checker``.
        verbose: Print each file name that is checked.
        allow_multiple_models: If True, files of several models are fine (remote buckets).

    Returns:
        Tuple (errors per file name, files with a usable name, variable names of those files).
    """
    file_errors: dict[str, list[str]] = {model.name: [] for model in model_files}
    valid_files: list[PurePath] = []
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
        if found_model != metadata["model"] and not allow_multiple_models:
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


def find_local_models(model_dir: Path) -> list[Path]:
    """Find the ``.nc`` files to check in a folder or a single file; exits with code 1 if none."""
    if model_dir.is_file():
        if model_dir.suffix != ".nc":
            print_error(f"The given file is not a .nc file: {model_dir}")
            raise typer.Exit(code=1)
        return [model_dir]
    if not model_dir.is_dir():
        print_error(f"The given path is neither a dir nor a file: {model_dir}")
        raise typer.Exit(code=1)
    return sorted(model_dir.glob("*.nc"))


def find_remote_models(
    source: str, settings: dict[str, str]
) -> tuple[RemoteSource, s3fs.S3FileSystem, list[PurePosixPath]]:
    """List the ``.zarr`` stores in a bucket; exits with code 1 if the bucket cannot be listed.

    Args:
        source: Bucket URL given on the command line.
        settings: Result of ``load_settings``.

    Returns:
        Tuple (parsed source, filesystem, store paths).
    """
    try:
        remote = parse_remote_source(source, settings)
        fs = get_filesystem(remote)
        stores, warnings = list_stores(fs, remote)
    except Exception as exc:
        print_error(f"Could not list {source}: {type(exc).__name__}: {str(exc)[:300]}")
        raise typer.Exit(code=1) from exc
    for warning in warnings:
        print_warning(warning)
    if remote.root.rstrip("/").endswith(".zarr"):
        # the pyaerocom reader needs the folder holding the store
        remote = remote._replace(
            root=str(PurePosixPath(remote.root.rstrip("/")).parent)
        )
    return remote, fs, [PurePosixPath(s) for s in stores]


def read_remote_models(
    remote: RemoteSource,
    settings: dict[str, str],
    file_vars_per_model: dict[str, list[str]],
    verbose: bool,
) -> int:
    """Initialise a pyaerocom bucket reader per model and read all its variables.

    Args:
        remote: The bucket to read.
        settings: Result of ``load_settings``.
        file_vars_per_model: Variable names found in the file names, per model name.
        verbose: Print more info.

    Returns:
        Number of failures (reader initialisation or variable reads).
    """
    failures = 0
    with s3_environment(remote, settings):
        for model, file_vars in sorted(file_vars_per_model.items()):
            print_stage(f"Pyaerocom reader for {model}")
            reader, error = init_remote_reader(remote, model)
            if reader is None:
                print_error(f"{model}: failed to initialise pyaerocom reader: {error}")
                failures += 1
                continue
            print_success(f"{model}: managed to initialise pyaerocom reader")
            failures += read_all_variables(reader, file_vars, verbose)
    return failures


def run_remote_reader_stage(
    remote: RemoteSource,
    settings: dict[str, str],
    valid_files: Sequence[PurePath],
    file_vars: list[str],
    verbose: bool,
) -> int:
    """Run the pyaerocom reader on a bucket, or skip with a warning if pyaerocom has no bucket support.

    Args:
        remote: The bucket to read.
        settings: Result of ``load_settings``.
        valid_files: Stores with a usable name.
        file_vars: Variable name of each store in ``valid_files``.
        verbose: Print more info.

    Returns:
        Number of failures.
    """
    if not pyaerocom_supports_buckets():
        print_warning(
            "Skipping pyaerocom reader stage: installed pyaerocom has no bucket support (needs the s3-read version)"
        )
        return 0
    vars_per_model: dict[str, list[str]] = {}
    for model, var in zip(valid_files, file_vars, strict=True):
        vars_per_model.setdefault(model.name.split("_")[1], []).append(var)
    return read_remote_models(remote, settings, vars_per_model, verbose)


@app.command()
def aerocom(
    model_dir: Annotated[
        str,
        typer.Argument(
            help="Folder with the model, a single .nc file, or a bucket: s3://bucket[/prefix] (credentials from .env, see .env.example) or https://host/bucket[/prefix] (public RGW). Locally only one model id per folder; buckets (.zarr stores) may hold several models",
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
    env_file: Annotated[
        Path,
        typer.Option(
            "--env-file",
            help="Path to the .env file with AWS_ACCESS_KEY_ID etc. for s3:// buckets (default: .env in the current folder)",
        ),
    ] = ENV_FILE,
):
    """Check aerocom3 model files (aerocom3_MODEL_VAR_LAYER_YEAR_FREQ.nc, or .zarr in buckets). All files are always checked."""
    set_only_failures(only_failures)
    print_stage("Looking for Models:")
    if is_remote(model_dir) and env_file != ENV_FILE and not env_file.is_file():
        print_error(f"The given --env-file does not exist: {env_file}")
        raise typer.Exit(code=1)
    settings = load_settings(env_file) if is_remote(model_dir) else {}
    model_files: Sequence[PurePath]
    if is_remote(model_dir):
        remote, fs, model_files = find_remote_models(model_dir, settings)
        report_source = Path(remote.display)
    else:
        remote, fs = None, None
        model_files = find_local_models(Path(model_dir))
        report_source = Path(model_dir)
    if len(model_files) == 0:
        print_error("Could not find any files in model dir")
        raise typer.Exit(code=1)
    print_success(f"Found {len(model_files)} files")

    print_stage("Checking Filenames:")
    file_errors, valid_files, file_vars = check_filenames(
        model_files, strict, verbose, allow_multiple_models=remote is not None
    )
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
        errors = (
            check_store(fs, str(model), strict)
            if fs is not None
            else check_modeldata(Path(model), strict)
        )
        file_errors[model.name] += errors
        for error in errors:
            print_error(f"{model.name}: {error}")
    write_report(report_dir, report_source, file_errors)
    n_failed = sum(1 for errors in file_errors.values() if errors)
    if n_failed:
        print_error(
            f"Check failed: {n_failed} of {len(model_files)} files have errors. Skipping the pyaerocom reader stage"
        )
        raise typer.Exit(code=1)
    print_success("Found no problems using xarray")

    if remote is not None:
        read_failures = run_remote_reader_stage(
            remote, settings, valid_files, file_vars, verbose
        )
        if read_failures:
            print_error(f"Check failed: {read_failures} pyaerocom reader failures")
            raise typer.Exit(code=1)
        print_summary(
            "Everything worked! Files are still not guaranteed to work, but the chances have increased"
        )
        return

    # Initialize Pyaerocom
    print_stage("Trying to Initiate Pyaerocom Reader with model")
    with reader_dir(Path(model_dir)) as pya_dir:
        reader, error = init_pya(pya_dir)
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
        print_error(
            f"Check failed: {read_failures} variables could not be read by pyaerocom"
        )
        raise typer.Exit(code=1)
    print_summary(
        "Everything worked! File is still not guaranteed to work, but the chances have increased"
    )


@app.command()
def emep(
    model_dir: Annotated[
        str,
        typer.Argument(
            help="Folder with one subfolder per year (e.g. 2019/) containing Base_(hour|day|month|fullrun).nc, or a bucket s3://bucket[/prefix] / https://host/bucket[/prefix] with Base_{freq}.zarr stores in the year folders",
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
    env_file: Annotated[
        Path,
        typer.Option(
            "--env-file",
            help="Path to the .env file with AWS_ACCESS_KEY_ID etc. for s3:// buckets (default: .env in the current folder)",
        ),
    ] = ENV_FILE,
):
    """Check EMEP MSC-W output (Base_{freq}.nc in year subfolders, or Base_{freq}.zarr in buckets)."""
    set_only_failures(only_failures)
    print_stage("Looking for EMEP files:")
    remote: RemoteSource | None = None
    fs: s3fs.S3FileSystem | None = None
    settings: dict[str, str] = {}
    files_per_folder: dict[PurePath, list[PurePath]]
    if is_remote(model_dir):
        if env_file != ENV_FILE and not env_file.is_file():
            print_error(f"The given --env-file does not exist: {env_file}")
            raise typer.Exit(code=1)
        settings = load_settings(env_file)
        try:
            remote = parse_remote_source(model_dir, settings)
            fs = get_filesystem(remote)
            files_per_folder, warnings, errors = find_emep_stores(fs, remote)
        except Exception as exc:
            print_error(
                f"Could not list {model_dir}: {type(exc).__name__}: {str(exc)[:300]}"
            )
            raise typer.Exit(code=1) from exc
        report_source = Path(remote.display)
    else:
        report_source = Path(model_dir)
        local_files, warnings, errors = find_emep_files(report_source)
        files_per_folder = {k: list[PurePath](v) for k, v in local_files.items()}
    for warning in warnings:
        print_warning(warning)
    if errors:
        for error in errors:
            print_error(error)
        write_report(report_dir, report_source, {"files": errors}, warnings)
        raise typer.Exit(code=1)
    n_files = sum(len(f) for f in files_per_folder.values())
    print_success(f"Found {n_files} files in {len(files_per_folder)} year folders")

    print_stage("Checking EMEP files with xarray")
    file_errors: dict[str, list[str]] = {}
    grids: dict[PurePath, tuple[np.ndarray, np.ndarray] | None] = {}
    variables: dict[PurePath, list[str]] = {}
    for path in (p for files in files_per_folder.values() for p in files):
        label = f"{path.parent.name}/{path.name}"
        if verbose:
            print_debug(f"Checking file {label}")
        errors, file_warnings, variables[path], grids[path] = check_emep_file(path, fs)
        file_errors[label] = errors
        for warning in file_warnings:
            print_warning(f"{label}: {warning}")
            warnings.append(f"{label}: {warning}")
        for error in errors:
            print_error(f"{label}: {error}")

    for label, errors in check_emep_folder_consistency(
        files_per_folder, grids, variables
    ).items():
        file_errors[label] = errors
        for error in errors:
            print_error(f"{label}: {error}")

    if any(file_errors.values()):
        write_report(report_dir, report_source, file_errors, warnings)
        print_error("Check failed due to the above errors")
        raise typer.Exit(code=1)
    print_success("Found no problems using xarray")

    if not skip_read:
        print_stage("Trying to read variables with pyaerocom (ReadMscwCtm)")
        if remote is not None and not pyaerocom_supports_buckets(mscw=True):
            print_warning(
                "Skipping pyaerocom reader stage: installed pyaerocom ReadMscwCtm has no bucket support (needs the s3-read version)"
            )
        else:
            failures = read_emep_variables(report_source, variables, remote, settings)
            file_errors.update(failures)
            for label, errors in failures.items():
                print_error(f"{label}: {errors[0]}")
    write_report(report_dir, report_source, file_errors, warnings)
    if any(file_errors.values()):
        print_error("Check failed due to the above errors")
        raise typer.Exit(code=1)
    print_summary(
        "Everything worked! Files are still not guaranteed to work, but the chances have increased"
    )


@app.command()
def cmip7(
    model_dir: Annotated[
        str,
        typer.Argument(
            help="Folder with CMIP7 .nc files / .zarr stores, or a bucket s3://bucket[/prefix] / https://host/bucket[/prefix] with .zarr stores. Names: <variable>_<branding>_<freq>_<region>_<grid>_<source>_<experiment>_<variant>_<start>-<end>",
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
            help="Skip the final stage that reads variables with pyaerocom (loads data, slow for big files)",
        ),
    ] = False,
    env_file: Annotated[
        Path,
        typer.Option(
            "--env-file",
            help="Path to the .env file with AWS_ACCESS_KEY_ID etc. for s3:// buckets (default: .env in the current folder)",
        ),
    ] = ENV_FILE,
):
    """Check CMIP7 files (.nc files or .zarr stores, one variable per file, as read by ReadCmip7)."""
    set_only_failures(only_failures)
    print_stage("Looking for CMIP7 files:")
    remote: RemoteSource | None = None
    fs: s3fs.S3FileSystem | None = None
    settings: dict[str, str] = {}
    names: dict[PurePath, Cmip7Name]
    if is_remote(model_dir):
        if env_file != ENV_FILE and not env_file.is_file():
            print_error(f"The given --env-file does not exist: {env_file}")
            raise typer.Exit(code=1)
        settings = load_settings(env_file)
        try:
            remote = parse_remote_source(model_dir, settings)
            fs = get_filesystem(remote)
            names, warnings, errors = find_cmip7_stores(fs, remote)
        except Exception as exc:
            print_error(
                f"Could not list {model_dir}: {type(exc).__name__}: {str(exc)[:300]}"
            )
            raise typer.Exit(code=1) from exc
        report_source = Path(remote.display)
    else:
        report_source = Path(model_dir)
        names, warnings, errors = find_cmip7_files(report_source)
    for warning in warnings:
        print_warning(warning)
    if errors:
        for error in errors:
            print_error(error)
        write_report(report_dir, report_source, {"files": errors}, warnings)
        raise typer.Exit(code=1)
    print_success(f"Found {len(names)} files")

    print_stage("Checking CMIP7 files with xarray")
    file_errors: dict[str, list[str]] = {}
    grids: dict[str, tuple[np.ndarray, np.ndarray] | None] = {}
    for path, name in names.items():
        if verbose:
            print_debug(f"Checking file {path.name}")
        errors, file_warnings, grids[path.name] = check_cmip7_file(path, name, fs)
        file_errors[path.name] = errors
        for warning in file_warnings:
            print_warning(f"{path.name}: {warning}")
            warnings.append(f"{path.name}: {warning}")
        for error in errors:
            print_error(f"{path.name}: {error}")

    by_file = {path.name: name for path, name in names.items()}
    stream_errors, stream_warnings = check_cmip7_streams(by_file)
    cross_errors = {**stream_errors, **check_cmip7_grids(by_file, grids)}
    supported = mapped_variables()
    if supported is None:
        print_warning(
            "Not checking that the variables are supported: installed pyaerocom has no ReadCmip7"
        )
    else:
        found = {n.variable for n in names.values()}
        variable_errors = check_any_mapped_variable(found, supported)
        if variable_errors:
            cross_errors["variables"] = variable_errors
    for warning in [*check_cmip7_simulations(by_file), *stream_warnings]:
        print_warning(warning)
        warnings.append(warning)
    for label, errors in cross_errors.items():
        file_errors[label] = errors
        for error in errors:
            print_error(f"{label}: {error}")

    if any(file_errors.values()):
        write_report(report_dir, report_source, file_errors, warnings)
        print_error("Check failed due to the above errors")
        raise typer.Exit(code=1)
    print_success("Found no problems using xarray")

    if not skip_read:
        print_stage("Trying to read variables with pyaerocom (ReadCmip7)")
        if not pyaerocom_has_cmip7():
            print_warning(
                "Skipping pyaerocom reader stage: installed pyaerocom has no ReadCmip7"
            )
        else:
            failures = read_cmip7_variables(str(report_source), names, remote, settings)
            file_errors.update(failures)
            for label, errors in failures.items():
                print_error(f"{label}: {errors[0]}")
    write_report(report_dir, report_source, file_errors, warnings)
    if any(file_errors.values()):
        print_error("Check failed due to the above errors")
        raise typer.Exit(code=1)
    print_summary(
        "Everything worked! Files are still not guaranteed to work, but the chances have increased"
    )


def detect_source_kind(source: str, env_file: Path) -> str:
    """Decide from the file names whether ``source`` holds aerocom3, EMEP or CMIP7 files; exits with code 1 if unclear.

    Args:
        source: Local path or bucket URL.
        env_file: The ``.env`` file for s3:// buckets.

    Returns:
        "aerocom", "emep" or "cmip7".
    """
    if is_remote(source):
        if env_file != ENV_FILE and not env_file.is_file():
            print_error(f"The given --env-file does not exist: {env_file}")
            raise typer.Exit(code=1)
        try:
            remote = parse_remote_source(source, load_settings(env_file))
            names = collect_remote_names(get_filesystem(remote), remote)
        except Exception as exc:
            print_error(
                f"Could not list {source}: {type(exc).__name__}: {str(exc)[:300]}"
            )
            raise typer.Exit(code=1) from exc
    else:
        names = collect_local_names(Path(source))
    kinds = classify_names(names)
    if len(kinds) != 1:
        found = (
            f"names of several kinds ({', '.join(sorted(kinds))})"
            if kinds
            else "no aerocom3, EMEP or CMIP7 file names"
        )
        print_error(
            f"Could not decide which checker to use: found {found} in {source}. Use the 'aerocom', 'emep' or 'cmip7' command"
        )
        raise typer.Exit(code=1)
    return kinds.pop()


@app.command()
def auto(
    model_dir: Annotated[
        str,
        typer.Argument(
            help="Folder, file or bucket URL (as for 'aerocom' and 'emep'). Files named aerocom3_* use the aerocom checker; Base_{freq}.nc/.zarr or <model>_<year>_<freq>.zarr use the EMEP checker; <var>_<branding>_<freq>_..._<start>-<end>.nc/.zarr use the CMIP7 checker",
        ),
    ],
    verbose: Annotated[
        bool, typer.Option("--verbose", "-v", help="Print more info about each file")
    ] = False,
    strict: Annotated[
        bool,
        typer.Option(
            "--strict",
            "-s",
            help="aerocom only: check everything, even things that might be okay",
        ),
    ] = False,
    report_dir: Annotated[
        Path,
        typer.Option("--report-dir", help="Folder where the JSON report is written"),
    ] = Path("reports"),
    only_failures: Annotated[
        bool,
        typer.Option(
            "--only-failures",
            "-f",
            help="Only print errors, warnings and a final summary",
        ),
    ] = False,
    skip_read: Annotated[
        bool,
        typer.Option(
            "--skip-read",
            help="EMEP and CMIP7 only: skip the final pyaerocom reading stage",
        ),
    ] = False,
    env_file: Annotated[
        Path, typer.Option("--env-file", help="Path to the .env file for s3:// buckets")
    ] = ENV_FILE,
):
    """Guess from the file names whether the files are aerocom3, EMEP or CMIP7, then run that checker."""
    kind = detect_source_kind(model_dir, env_file)
    print_success(f"Detected {kind} files, using the {kind} checker")
    if kind == "aerocom":
        aerocom(
            model_dir=model_dir,
            verbose=verbose,
            strict=strict,
            report_dir=report_dir,
            only_failures=only_failures,
            env_file=env_file,
        )
    else:
        checker = cmip7 if kind == "cmip7" else emep
        checker(
            model_dir=model_dir,
            verbose=verbose,
            report_dir=report_dir,
            only_failures=only_failures,
            skip_read=skip_read,
            env_file=env_file,
        )


if __name__ == "__main__":
    app()
