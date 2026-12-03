"""Commande de vérification des données réelles : lecture + `prepare_run`, SANS rien insérer.

Hors ligne par construction : ni base de données, ni client LLM, ni configuration applicative
(un test vérifie ces imports). Elle n'affiche que des informations sans valeur : comptes, noms
canoniques et erreurs au format habituel. Elle est lancée par l'utilisateur, jamais par
l'assistant de code.
"""

import sys
from pathlib import Path
from typing import TextIO

from race_telemetry_agent.pipeline import (
    CanonicalRun,
    PipelineError,
    RunRejectedError,
    prepare_run,
)
from race_telemetry_agent.pipeline.model import CAR_CHANNELS, TYRE_MEASURES
from race_telemetry_agent.real_data.errors import RealDataError
from race_telemetry_agent.real_data.reader import RealRunReader


def _percent(part: int, total: int) -> str:
    return f"{100 * part / total:.2f} %" if total else "n/a"


def _null_counts(run: CanonicalRun) -> tuple[dict[str, int], int]:
    nulls = dict.fromkeys(TYRE_MEASURES, 0)
    rows = 0
    for lap in run.laps:
        for row in lap.tyre_samples:
            rows += 1
            for measure in TYRE_MEASURES:
                nulls[measure] += getattr(row, measure) is None
    return nulls, rows


def run_check(data_dir: Path, out: TextIO) -> int:
    """Retourne 0 si tous les runs sont exploitables, 1 sinon."""
    try:
        reader = RealRunReader.load(data_dir)
    except RealDataError as error:
        print(f"Erreur : {error}", file=out)
        return 1
    config = reader.pipeline_config
    specs = reader.specs()
    errors: list[str] = []
    runs = laps = source_samples = rows_10hz = tyre_rows = 0
    missing = dict.fromkeys((*CAR_CHANNELS, *TYRE_MEASURES), 0)
    filled = dict.fromkeys(CAR_CHANNELS, 0)
    nulls = dict.fromkeys(TYRE_MEASURES, 0)
    for spec in specs:
        try:
            raw, report = reader.read_run(spec)
            run = prepare_run(raw, config)
        except (RealDataError, PipelineError) as error:
            errors.extend(error.messages if isinstance(error, RunRejectedError) else [str(error)])
            continue
        except Exception as error:  # message d'une erreur inattendue : peut contenir des valeurs
            errors.append(f"run {spec.run_id} : erreur inattendue ({type(error).__name__})")
            continue
        runs += 1
        laps += len(run.laps)
        source_samples += report.source_samples
        rows_10hz += sum(len(lap.samples) for lap in run.laps)
        for name, count in report.missing.items():
            missing[name] += count
        for name, count in report.filled.items():
            filled[name] += count
        run_nulls, run_rows = _null_counts(run)
        tyre_rows += run_rows
        for measure, count in run_nulls.items():
            nulls[measure] += count

    print(f"Runs lus : {runs} sur {len(specs)}", file=out)
    print(f"Tours : {laps}", file=out)
    print(f"Échantillons source : {source_samples}", file=out)
    print(f"Échantillons à {config.target_rate_hz} Hz : {rows_10hz}", file=out)
    print(
        "Trous à la source, par champ canonique (les 4 roues additionnées pour un pneu) :", file=out
    )
    for name, count in missing.items():
        print(f"  {name} : {count}", file=out)
    print("Valeurs comblées par interpolation (gaps.max_fill_samples) :", file=out)
    for name, count in filled.items():
        print(f"  {name} : {count}", file=out)
    print(
        f"Valeurs NULL après la chaîne commune, par mesure de pneu "
        f"({tyre_rows} lignes tyre_sample) :",
        file=out,
    )
    for measure, count in nulls.items():
        print(f"  {measure} : {count} ({_percent(count, tyre_rows)})", file=out)
    print(f"Erreurs : {len(errors)}", file=out)
    for message in errors:
        print(f"  {message}", file=out)
    print("Rien n'a été inséré en base.", file=out)
    return 1 if errors else 0


def main(argv: list[str] | None = None, out: TextIO | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="race_telemetry_agent.real_data")
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", help="vérifie les données réelles, sans rien insérer")
    check.add_argument("--dir", type=Path, default=Path("data/real"), help="dossier des données")
    args = parser.parse_args(argv)
    return run_check(args.dir, out or sys.stdout)
