# Données — convention de dossiers

```
data/
├── README.md        ce fichier (commité)
├── real/            VRAIES données de télémétrie — créé localement, JAMAIS versionné
└── synthetic/       générateur de données synthétiques (même schéma que les vraies) — commité
    └── generated/   sortie du générateur — ignorée (régénérable)
```

## `real/` — données réelles

- Le dossier n'existe pas dans le dépôt : le créer à la main sur son poste
  (`mkdir data/real`), puis y déposer les fichiers réels fournis (CSV, Parquet…) et la
  configuration de l'adaptateur `RealDataSource`.
- Règle sans exception : **rien** sous `data/real/` n'entre dans git, pas même un `.gitkeep`.
- Double protection :
  1. `.gitignore` ignore le dossier `data/real/` entier (et l'ancien nom `data/raw/`) ;
  2. le hook pre-commit `forbid-real-data` refuse tout fichier de `data/real/` ou `data/raw/`,
     même ajouté de force (`git add -f`).
- Le dossier `data/` est aussi exclu des images Docker (`.dockerignore`).

## `synthetic/` — données synthétiques

- Jeu de données de développement, généré par script avec le même schéma que les données réelles.
- La sortie va dans `synthetic/generated/`, ignorée par git (régénérable à l'identique) ;
  le générateur et ses paramètres (graine aléatoire) sont commités.

L'application n'accède jamais à ces fichiers directement : elle passe par l'interface
`DataSource` (synthétique / réel / FastF1), qui ingère les données dans PostgreSQL.
