import { lazy, Suspense } from "react";

// Chargé à la demande : plotly pèse plusieurs Mo, il ne doit pas bloquer la page d'état.
const Plot = lazy(() => import("./Plot"));

// Données FACTICES : simple vérification que la chaîne react-plotly.js fonctionne.
const laps = Array.from({ length: 20 }, (_, i) => i + 1);
const tyreTempC = laps.map((lap) => 80 + 15 * (1 - Math.exp(-lap / 4)) + Math.sin(lap) * 1.5);

export function DemoChart() {
  return (
    <section className="demo-chart" aria-label="Graphique de démonstration">
      <h2>Graphique de démonstration</h2>
      <p className="demo-chart__note">Données factices — vérifie l'intégration Plotly.</p>
      <Suspense fallback={<p className="demo-chart__note">Chargement du graphique…</p>}>
        <Plot
          data={[
            {
              type: "scatter",
              mode: "lines+markers",
              x: laps,
              y: tyreTempC,
              name: "Pneu AVG (factice)",
            },
          ]}
          layout={{
            autosize: true,
            height: 320,
            margin: { t: 16, r: 16, b: 48, l: 56 },
            xaxis: { title: { text: "Tour" } },
            yaxis: { title: { text: "Température (°C)" } },
            paper_bgcolor: "rgba(0,0,0,0)",
            plot_bgcolor: "rgba(0,0,0,0)",
          }}
          config={{ displayModeBar: false, responsive: true }}
          useResizeHandler
          style={{ width: "100%" }}
        />
      </Suspense>
    </section>
  );
}
