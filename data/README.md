# Données — convention de dossiers

```
data/
├── README.md        ce fichier (commité)
├── real/            VRAIES données de télémétrie — créé localement, JAMAIS versionné
└── synthetic/       données synthétiques (même schéma que les vraies)
    ├── config.yaml      paramètres du générateur, graine comprise — commité
    ├── fingerprint.txt  empreinte de référence des données générées — commitée
    └── generated/       sortie du générateur — ignorée (régénérable)
```

## `real/` — données réelles

- Le dossier n'existe pas dans le dépôt : le créer à la main sur son poste
  (`mkdir data/real`), puis y déposer :
  - un fichier Parquet par run (échantillons à 100 Hz) ;
  - `runs.yaml`, écrit à la main : circuits, métadonnées de chaque run et alias de
    pseudonymisation (pilote, écurie, voiture) ;
  - `mapping.yaml`, écrit à la main : correspondance entre les canaux du fichier et les noms
    canoniques, avec leurs unités.
- Le format exact de `runs.yaml` et `mapping.yaml` sera documenté avec l'adaptateur
  `RealDataSource`, sur un exemple aux noms inventés.
- Règle sans exception : **rien** sous `data/real/` n'entre dans git, pas même un `.gitkeep`.
- Double protection :
  1. `.gitignore` ignore le dossier `data/real/` entier (et l'ancien nom `data/raw/`) ;
  2. le hook pre-commit `forbid-real-data` refuse tout fichier de `data/real/` ou `data/raw/`,
     même ajouté de force (`git add -f`).
- Le dossier `data/` est aussi exclu des images Docker (`.dockerignore`), et des outils de
  qualité (mypy, ruff).

## `synthetic/` — données synthétiques

- Jeu de données de développement, généré par script avec le même schéma que les données réelles,
  et des noms de pilotes, d'écuries et de circuits inventés.
- Le code du générateur vit dans le backend
  (`backend/src/race_telemetry_agent/synthetic/`) ; ses paramètres sont dans
  `synthetic/config.yaml`, seule source (aucune valeur par défaut dans le code).
- La sortie va dans `synthetic/generated/`, ignorée par git (régénérable à l'identique).
- Les identifiants sont déterministes : même configuration, mêmes identifiants.
- **En cours de refonte** (étape 2) : le modèle de données passe à des runs échantillonnés ;
  `config.yaml` et la sortie du générateur actuel seront remplacés.

Commandes, depuis la racine du dépôt :

```bash
uv run python -m race_telemetry_agent.synthetic generate      # écrit synthetic/generated/
uv run python -m race_telemetry_agent.synthetic fingerprint   # compare à la référence
```

### Empreinte de référence

`synthetic/fingerprint.txt` contient le SHA-256 de chaque fichier généré. Un test échoue si les
données changent : changement voulu du générateur ou de `config.yaml`, ou effet d'une nouvelle
version de numpy ou de pandas. La vérité terrain de l'évaluation (`eval/questions.yaml`, à venir)
est alors à revoir.

Pour accepter volontairement le changement (met à jour l'empreinte et régénère les fichiers),
puis commiter `fingerprint.txt` :

```bash
uv run python -m race_telemetry_agent.synthetic fingerprint --update
```

L'application n'accède jamais à ces fichiers directement : elle passe par l'interface
`DataSource` (synthétique / réel / FastF1), qui ingère les données dans PostgreSQL.
