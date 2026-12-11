"""Empreinte des données synthétiques : SHA-256 des lignes canoniques (après `prepare_run`).

Les valeurs sont déjà arrondies par la chaîne commune, et `repr` d'un `float` est la forme la
plus courte qui le restitue : l'empreinte est la même sous Windows et sous Linux tant que la
génération donne les mêmes valeurs arrondies.
"""

import hashlib
from collections.abc import Iterable

from race_telemetry_agent.pipeline import CanonicalRun


def _feed(digest: "hashlib._Hash", rows: Iterable[tuple[object, ...]], tag: str) -> None:
    digest.update(tag.encode())
    digest.update("".join(map(tuple.__repr__, rows)).encode())


def fingerprint(runs: Iterable[CanonicalRun]) -> str:
    digest = hashlib.sha256()
    for run in runs:
        digest.update(
            repr(
                (
                    run.run_id,
                    run.circuit,
                    run.car,
                    run.driver,
                    run.tyre_type,
                    None if run.run_date is None else run.run_date.isoformat(),
                    run.track_temp_c,
                    run.air_temp_c,
                    run.sample_rate_hz,
                )
            ).encode()
        )
        for lap in run.laps:
            digest.update(
                repr(
                    (
                        lap.lap_id,
                        lap.lap_number,
                        lap.lap_status,
                        lap.lap_time_s,
                        lap.avg_speed_kph,
                        lap.max_speed_kph,
                    )
                ).encode()
            )
            _feed(digest, lap.samples, "s")
            _feed(digest, lap.tyre_samples, "t")
            _feed(digest, lap.sectors, "c")
            _feed(digest, lap.tyre_laps, "l")
    return digest.hexdigest()
