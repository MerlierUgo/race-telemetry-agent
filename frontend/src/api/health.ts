// Contrat de GET /health (miroir des modèles Pydantic de backend/.../api/health.py).

export type ServiceState = "ok" | "degraded" | "down";

export interface ServiceStatus {
  status: ServiceState;
  latency_ms: number | null;
  detail: string | null;
}

export type LLMProvider = "mistral" | "ollama" | "azure_openai";

export const LLM_PROVIDER_LABELS: Record<LLMProvider, string> = {
  mistral: "Mistral (API)",
  ollama: "Ollama (local)",
  azure_openai: "Azure OpenAI",
};

export interface HealthResponse {
  status: "ok" | "degraded";
  version: string;
  llm_provider: LLMProvider;
  services: {
    api: ServiceStatus;
    postgres: ServiceStatus;
    llm: ServiceStatus;
  };
}

export async function fetchHealth(signal?: AbortSignal): Promise<HealthResponse> {
  const response = await fetch("/api/health", { signal });
  if (!response.ok) {
    throw new Error(`L'API a répondu ${response.status}`);
  }
  return (await response.json()) as HealthResponse;
}
