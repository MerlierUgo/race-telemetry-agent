// Contrat de GET /health (miroir des modèles Pydantic de backend/.../api/health.py).

export type ServiceState = "ok" | "degraded" | "down";

export interface ServiceStatus {
  status: ServiceState;
  latency_ms: number | null;
  detail: string | null;
}

export interface HealthResponse {
  status: "ok" | "degraded";
  version: string;
  services: {
    api: ServiceStatus;
    postgres: ServiceStatus;
    ollama: ServiceStatus;
  };
}

export async function fetchHealth(signal?: AbortSignal): Promise<HealthResponse> {
  const response = await fetch("/api/health", { signal });
  if (!response.ok) {
    throw new Error(`L'API a répondu ${response.status}`);
  }
  return (await response.json()) as HealthResponse;
}
