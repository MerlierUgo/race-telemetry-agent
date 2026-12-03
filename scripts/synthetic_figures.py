"""Figures de contrôle des données synthétiques (HTML autonomes, ouvrables dans un navigateur).

    uv run python scripts/synthetic_figures.py

Écrit dans `data/synthetic/generated/` (ignoré par git) : vitesse d'un tour en fonction de la
distance, température et pression des quatre pneus sur un run, meilleur tour de deux pilotes
sur un même circuit. Les données passent par `prepare_run`, comme à l'ingestion.
"""

import argparse
from collections.abc import Sequence
from pathlib import Path

import plotly.graph_objects as go
from plotly.subplots import make_subplots

from race_telemetry_agent.db.schema import TYRE_POSITIONS
from race_telemetry_agent.pipeline import CanonicalLap, CanonicalRun, prepare_run
from race_telemetry_agent.synthetic import SyntheticDataSource, load_config, plan_runs

COLORS = {"FL": "#1f77b4", "FR": "#d62728", "RL": "#17becf", "RR": "#ff7f0e"}


def best_normal_lap(run: CanonicalRun) -> CanonicalLap:
    return min(
        (lap for lap in run.laps if lap.lap_status == "normal"), key=lambda lap: lap.lap_time_s
    )


def lap_label(run: CanonicalRun, lap: CanonicalLap) -> str:
    minutes, seconds = divmod(lap.lap_time_s, 60)
    time = f"{int(minutes)}:{seconds:06.3f}"
    return f"{run.driver.alias}, run {run.run_id}, {run.tyre_type}, tour {lap.lap_number} ({time})"


def speed_figure(run: CanonicalRun, lap: CanonicalLap) -> go.Figure:
    figure = go.Figure(
        go.Scatter(
            x=[s.distance_m for s in lap.samples],
            y=[s.speed_kph for s in lap.samples],
            mode="lines",
            name="vitesse",
        )
    )
    for sector in (run.circuit.sector1_end_m, run.circuit.sector2_end_m):
        figure.add_vline(x=sector, line_dash="dot", line_color="grey")
    figure.update_layout(
        title=f"Vitesse en fonction de la distance — {run.circuit.name} — {lap_label(run, lap)}",
        xaxis_title="distance (m)",
        yaxis_title="vitesse (km/h)",
    )
    return figure


def tyre_figure(run: CanonicalRun) -> go.Figure:
    figure = make_subplots(rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.08)
    for position in TYRE_POSITIONS:
        t, temp, pressure = [], [], []
        for lap in run.laps:
            rows = [r for r in lap.tyre_samples if r.position == position]
            t += [lap.samples[r.sample_index].t_run_s for r in rows]
            temp += [r.temp_c for r in rows]
            pressure += [r.pressure_bar for r in rows]
        for row, values in ((1, temp), (2, pressure)):
            figure.add_trace(
                go.Scatter(
                    x=t,
                    y=values,
                    mode="lines",
                    name=position,
                    legendgroup=position,
                    showlegend=row == 1,
                    line={"color": COLORS[position]},
                ),
                row=row,
                col=1,
            )
    for lap in run.laps:
        figure.add_vline(x=lap.samples[0].t_run_s, line_dash="dot", line_color="lightgrey")
    figure.update_yaxes(title_text="température (°C)", row=1, col=1)
    figure.update_yaxes(title_text="pression (bar)", row=2, col=1)
    figure.update_xaxes(title_text="temps depuis le début du run (s)", row=2, col=1)
    statuses = ", ".join(f"{lap.lap_number}:{lap.lap_status}" for lap in run.laps)
    figure.update_layout(
        title=f"Pneus — {run.driver.alias}, run {run.run_id}, {run.tyre_type}, {run.circuit.name}"
        f"<br><sup>{statuses}</sup>"
    )
    return figure


def comparison_figure(
    first: tuple[CanonicalRun, CanonicalLap], second: tuple[CanonicalRun, CanonicalLap]
) -> go.Figure:
    figure = go.Figure()
    for run, lap in (first, second):
        figure.add_trace(
            go.Scatter(
                x=[s.distance_m for s in lap.samples],
                y=[s.speed_kph for s in lap.samples],
                mode="lines",
                name=lap_label(run, lap),
            )
        )
    figure.update_layout(
        title=f"Meilleur tour de deux pilotes — {first[0].circuit.name}",
        xaxis_title="distance (m)",
        yaxis_title="vitesse (km/h)",
        legend={"orientation": "h", "y": -0.2},
    )
    return figure


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path("data/synthetic/config.yaml"))
    parser.add_argument("--output", type=Path, default=Path("data/synthetic/generated"))
    args = parser.parse_args(argv)
    config = load_config(args.config)
    source = SyntheticDataSource(config)
    pipeline = config.pipeline.pipeline_config()
    plans = plan_runs(config)

    def prepared(run_id: int) -> CanonicalRun:
        plan = next(p for p in plans if p.run_id == run_id)
        return prepare_run(source.make_run(plan), pipeline)

    circuit = config.circuits[0]
    on_circuit = [p for p in plans if p.circuit.circuit_id == circuit.circuit_id]
    first_plan = on_circuit[0]
    other_plan = next(p for p in on_circuit if p.driver.driver_id != first_plan.driver.driver_id)
    long_plan = max((p for p in plans if p.laps >= 6), key=lambda p: p.laps)

    first, other, long_run = (
        prepared(first_plan.run_id),
        prepared(other_plan.run_id),
        prepared(long_plan.run_id),
    )
    lap = best_normal_lap(first)
    args.output.mkdir(parents=True, exist_ok=True)
    figures = {
        "vitesse_tour.html": speed_figure(first, lap),
        "pneus_run.html": tyre_figure(long_run),
        "comparaison_pilotes.html": comparison_figure(
            (first, lap), (other, best_normal_lap(other))
        ),
    }
    for name, figure in figures.items():
        figure.write_html(args.output / name, include_plotlyjs=True)
        print(args.output / name)


if __name__ == "__main__":
    main()
