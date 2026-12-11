# ADR 0005 — Ingestion par COPY et deux piles séparées

- **Statut** : accepté
- **Date** : 2026-12-03
- **Étape** : V0, étape 2 (bloc D)

## Contexte

Le développement se fait sur des données synthétiques avec un LLM externe (Mistral, qui peut
entraîner sur les données reçues). Les données réelles ne doivent atteindre que `ollama` ou
`azure_openai`. Une même base ne doit donc jamais pouvoir passer d'un monde à l'autre sans
qu'on s'en aperçoive. Certaines métadonnées réelles (date, températures, sens du circuit)
peuvent être inconnues.

## Décision

- **Deux projets compose** : `docker-compose.yml` (développement, données synthétiques) et
  `docker-compose.real.yml` (projet `race-telemetry-agent-real`, volume `pgdata` propre,
  `--env-file .env.real`, ports décalés). `db-init` de la pile de développement ingère le
  jeu synthétique au premier `up` (`--if-empty`) ; celui de la pile réelle ne fait
  qu'amorcer et migrer. L'ingestion réelle est un service à profil (`ingest`), lancé à la main
  avec `run --rm` ; il monte `data/real` en lecture seule.
- **Verrou de pile** : `ingest real` refuse de s'exécuter sans `REQUIRE_REAL_DATA_ALLOWED=true`,
  variable posée seulement par les services de `docker-compose.real.yml`. Lancée depuis l'hôte,
  la commande lirait `.env` et viserait la base de développement ; le refus de mélange ne
  protège pas une base de développement encore vide.
- **Ingestion** (`python -m race_telemetry_agent.ingest synthetic|real`) : rôle propriétaire,
  `COPY` binaire, **une transaction** (tout ou rien), **idempotente** (TRUNCATE puis
  chargement, verrou consultatif). Elle refuse de remplacer des données d'une nature par
  l'autre (`dataset_info`). Les erreurs de base sont résumées sans valeur (type, SQLSTATE,
  table, contrainte) : le message PostgreSQL, lui, cite la ligne fautive. Une erreur
  inattendue (pandas, pyarrow...) n'est décrite que par son type.
- **Garde au démarrage du backend** : avec un fournisseur non autorisé, il lit `dataset_info`
  et refuse de démarrer sur des données réelles ; si la lecture est impossible il refuse aussi
  (échec fermé). Avec un fournisseur autorisé, aucune requête. La pile réelle ajoute
  `REQUIRE_REAL_DATA_ALLOWED=true` : le fournisseur est contrôlé dès la configuration.
- **Migration 0004** : `run.run_date`, `run.track_temp_c`, `run.air_temp_c` et
  `circuit.direction` deviennent nullables. NULL = inconnu, jamais une valeur plausible ; les
  CHECK existants acceptent NULL. Le retour arrière échoue si un inconnu est présent.

## Alternatives écartées

- **Une seule base avec un drapeau** : une erreur de configuration suffit à mélanger les
  données ; deux volumes rendent le mélange impossible.
- **Ingestion réelle dans `db-init`** : elle partirait à chaque `up`, sans décision de
  l'utilisateur.
- **Upsert incrémental** : l'idempotence par remplacement complet est plus simple à vérifier
  et le volume (quelques dizaines de runs) la rend peu coûteuse.
- **Valeurs par défaut pour les métadonnées inconnues** : fausserait les réponses de l'agent.

## Conséquences

- ✅ Les données réelles n'entrent jamais dans la base de développement.
- ✅ Relancer l'ingestion donne toujours le même état.
- ⚠️ Une ingestion remplace tout le contenu : pas d'ajout d'un run isolé (à reconsidérer si
  les volumes augmentent).
- ⚠️ Passer une pile d'une nature à l'autre exige de recréer son volume.
- ⚠️ Sur un run entier, la requête température des 4 pneus lit `tyre_sample` en séquentiel
  (≈ 70-160 ms) : la clé primaire n'est utilisable que par son préfixe `lap_id`. Aucun index
  ajouté sans besoin mesuré.
