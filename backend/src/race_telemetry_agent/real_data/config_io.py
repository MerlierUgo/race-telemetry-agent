"""Lecture des fichiers YAML écrits à la main, avec des erreurs qui ne citent aucune valeur.

Une erreur de validation pydantic contient la valeur reçue ; on n'en garde que l'emplacement et
le message standard. Les clés choisies par l'utilisateur (alias, noms de circuit) sont masquées.
"""

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ValidationError

from race_telemetry_agent.real_data.errors import RealDataError


def _models_in(annotation: Any) -> list[type[BaseModel]]:
    """Modèles pydantic cités dans une annotation (y compris dans `list[...]`, `dict[...]`)."""
    models: list[type[BaseModel]] = []
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        models.append(annotation)
    for argument in getattr(annotation, "__args__", ()):
        models.extend(_models_in(argument))
    return models


def known_names(root: type[BaseModel]) -> frozenset[str]:
    """Noms de champs des modèles (seuls noms qu'une erreur peut citer, avec les indices)."""
    names: set[str] = set()
    seen: set[type[BaseModel]] = set()
    pending = [root]
    while pending:
        model = pending.pop()
        if model in seen:
            continue
        seen.add(model)
        for name, info in model.model_fields.items():
            names.add(name)
            pending.extend(_models_in(info.annotation))
    return frozenset(names)


def _where(location: tuple[int | str, ...], allowed: frozenset[str]) -> str:
    parts = []
    for part in location:
        if isinstance(part, int):
            parts.append(f"[{part}]")
        else:
            parts.append(part if part in allowed else "<clé>")
    return ".".join(parts).replace(".[", "[") or "<racine>"


def load_model[M: BaseModel](path: Path, model: type[M], label: str) -> M:
    """Charge `path` (YAML) et le valide ; `label` (`mapping`, `runs`) tient lieu de nom."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        raise RealDataError(f"{label} : fichier illisible ou absent") from None
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as error:
        mark = getattr(error, "problem_mark", None)
        line = f" (ligne {mark.line + 1})" if mark is not None else ""
        raise RealDataError(f"{label} : YAML invalide{line}") from None
    allowed = known_names(model)
    try:
        return model.model_validate(data)
    except ValidationError as error:
        problems = sorted({f"{_where(e['loc'], allowed)} : {e['msg']}" for e in error.errors()})
        raise RealDataError(f"{label} : " + " ; ".join(problems)) from None
