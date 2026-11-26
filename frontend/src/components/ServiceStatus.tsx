import type { ServiceState, ServiceStatus as Status } from "../api/health";

const LABELS: Record<ServiceState | "unknown", string> = {
  ok: "Opérationnel",
  degraded: "Dégradé",
  down: "Indisponible",
  unknown: "Inconnu",
};

interface Props {
  name: string;
  description: string;
  /** `null` : état pas encore connu (chargement, ou API injoignable). */
  status: Status | null;
}

export function ServiceStatusCard({ name, description, status }: Props) {
  const state = status?.status ?? "unknown";
  return (
    <li className={`service service--${state}`}>
      <div className="service__header">
        <span className="service__dot" aria-hidden="true" />
        <h2 className="service__name">{name}</h2>
        <span className="service__state">{LABELS[state]}</span>
      </div>
      <p className="service__description">{description}</p>
      <dl className="service__meta">
        {status?.latency_ms != null && (
          <>
            <dt>Latence</dt>
            <dd>{status.latency_ms.toFixed(0)} ms</dd>
          </>
        )}
        {status?.detail && (
          <>
            <dt>Détail</dt>
            <dd>{status.detail}</dd>
          </>
        )}
      </dl>
    </li>
  );
}
