# Données — convention de dossiers

```
data/
├── README.md        ce fichier (commité)
├── real/            VRAIES données de télémétrie — créé localement, JAMAIS versionné
└── synthetic/       données synthétiques (même schéma que les vraies)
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
- `synthetic/config.yaml` : tous les paramètres (graine, circuits en segments, pilotes, voitures,
  types de pneus, bruit). `synthetic/fingerprint.txt` : empreinte SHA-256 des lignes canoniques,
  identique sous Windows et sous Linux ; elle change si une donnée ou un paramètre change.
- `synthetic/generated/` (ignoré par git) : figures de contrôle, `scripts/synthetic_figures.py`.
- Générateur : `race_telemetry_agent.synthetic` ; commande `python -m race_telemetry_agent.synthetic`.

L'application n'accède jamais à ces fichiers directement : elle passe par l'interface
`DataSource` (synthétique / réel / FastF1), qui ingère les données dans PostgreSQL.
