"""Erreurs de la lecture des données réelles.

Leur message ne contient JAMAIS une valeur, un nom de colonne source, un nom de fichier ni un
nom réel (pilote, écurie, voiture, circuit) : il ne cite que le numéro de run, les noms
canoniques et les clés du mapping.
"""


class RealDataError(ValueError):
    """Données réelles ou fichiers de description inexploitables."""


class RealDataNotAllowedError(RealDataError):
    """Fournisseur LLM non autorisé avec des données réelles (voir `Settings.real_data_allowed`)."""
