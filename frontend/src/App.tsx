import { useCallback, useEffect, useState } from "react";

import {
  fetchHealth,
  LLM_PROVIDER_LABELS,
  type HealthResponse,
  type ServiceStatus,
} from "./api/health";
import { DemoChart } from "./components/DemoChart";
import { ServiceStatusCard } from "./components/ServiceStatus";

const REFRESH_MS = 10_000;

const API_UNREACHABLE: ServiceStatus = {
  status: "down",
  latency_ms: null,
  detail: "Le backend ne répond pas",
};

type State =
  | { kind: "loading" }
  | { kind: "ready"; health: HealthResponse; checkedAt: Date }
  | { kind: "error"; message: string; checkedAt: Date };

export default function App() {
  const [state, setState] = useState<State>({ kind: "loading" });

  const refresh = useCallback(async (signal?: AbortSignal) => {
    try {
      const health = await fetchHealth(signal);
      setState({ kind: "ready", health, checkedAt: new Date() });
    } catch (error) {
      if (signal?.aborted) return;
      const message = error instanceof Error ? error.message : String(error);
      setState({ kind: "error", message, checkedAt: new Date() });
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void refresh(controller.signal);
    const timer = window.setInterval(() => void refresh(controller.signal), REFRESH_MS);
    return () => {
      controller.abort();
      window.clearInterval(timer);
    };
  }, [refresh]);

  const services = state.kind === "ready" ? state.health.services : null;
  const overall =
    state.kind === "ready" ? state.health.status : state.kind === "error" ? "down" : "loading";

  return (
    <main className="page">
      <header className="page__header">
        <h1>Race Telemetry Agent</h1>
        <span className={`badge badge--${overall}`}>
          {overall === "ok" && "Tous les services sont opérationnels"}
          {overall === "degraded" && "Service dégradé"}
          {overall === "down" && "API injoignable"}
          {overall === "loading" && "Vérification…"}
        </span>
      </header>

      <ul className="services">
        <ServiceStatusCard
          name="API"
          description="Backend FastAPI"
          status={services?.api ?? (state.kind === "error" ? API_UNREACHABLE : null)}
        />
        <ServiceStatusCard
          name="PostgreSQL"
          description="Base de données de télémétrie"
          status={services?.postgres ?? null}
        />
        <ServiceStatusCard
          name="LLM"
          description={
            state.kind === "ready"
              ? `Fournisseur : ${LLM_PROVIDER_LABELS[state.health.llm_provider]}`
              : "Fournisseur LLM"
          }
          status={services?.llm ?? null}
        />
      </ul>

      <DemoChart />

      <footer className="page__footer">
        {state.kind === "error" && <p className="error">{state.message}</p>}
        {state.kind !== "loading" && (
          <p>
            Dernière vérification : {state.checkedAt.toLocaleTimeString("fr-FR")}
            {state.kind === "ready" && ` · version ${state.health.version}`}
            {" · "}
            <button type="button" onClick={() => void refresh()}>
              Rafraîchir
            </button>
          </p>
        )}
      </footer>
    </main>
  );
}
