# ADR 0002 — Fournisseur LLM configurable, Mistral en développement

- **Statut** : accepté
- **Date** : 2026-11-26
- **Étape** : V0, entre l'étape 1 et l'étape 2 (changement de cadrage)

## Contexte

Le cadrage initial prévoyait un LLM open source local via Ollama, installé sur le poste.
Ollama ne peut pas être installé sur le poste de développement (Windows). Il faut pourtant
un LLM avec tool calling pour développer l'agent, sans renoncer à un mode 100 % local ni à la
cible Azure OpenAI.

Le plan gratuit « Experiment » de Mistral convient pour le développement, mais les données
envoyées peuvent servir à l'entraînement des modèles : aucune donnée réelle ne doit y transiter.

## Décision

- Le fournisseur est choisi par `LLM_PROVIDER` = `mistral` | `ollama` | `azure_openai`, derrière
  l'abstraction LangChain (branchée à l'étape 3). Seules les variables du fournisseur actif
  sont obligatoires ; une configuration incomplète fait échouer le démarrage.
- **Mistral** est le fournisseur de développement (`mistral-small-latest`, tool calling).
- **Ollama** devient un service Docker optionnel (profil compose `llm`, image `ollama/ollama`
  épinglée, volume nommé `ollama_models`) : plus aucune installation sur le poste.
- **Azure OpenAI** reste la cible de déploiement.
- **Règle de sécurité** : `RealDataSource` refuse de démarrer si `LLM_PROVIDER` n'est ni
  `ollama` ni `azure_openai` (propriété `Settings.real_data_allowed`).
- Les clés API sont des `SecretStr` ; `hide_input_in_errors` empêche qu'une erreur de
  validation les affiche ; `/health` et les logs ne les exposent jamais (testé).
- `/health` vérifie le fournisseur configuré par un appel léger sans génération
  (Mistral : `GET /v1/models` ; Ollama : `GET /api/tags` ; Azure : `GET /openai/models`),
  avec le timeout existant et un cache pour préserver le quota : 60 s pour un succès,
  10 s pour un échec (une coupure brève ne reste pas affichée).

## Conséquences

- ✅ Développement possible sans installation locale ; bascule de fournisseur par configuration.
- ✅ La frontière « données réelles » est garantie par le code, pas seulement par une consigne.
- ⚠️ Le projet n'est plus « 100 % local » par défaut : le LLM de développement est une API externe
  (dépendance réseau, quota, latence variable). Les mesures de latence de l'évaluation dépendront
  du fournisseur : il devra être enregistré avec chaque score.
- ⚠️ Le comportement de l'agent (tool calling, qualité des réponses) peut différer d'un fournisseur
  à l'autre : l'évaluation devra pouvoir tourner sur chacun.
- ⚠️ Une clé Mistral manquante empêche le backend de démarrer avec `LLM_PROVIDER=mistral`.
