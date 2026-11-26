Clôture de l'étape en cours. Description de l'étape : $ARGUMENTS

Exécute dans l'ordre, et saute proprement toute étape dont l'outil n'existe pas encore (indique-le simplement dans le journal) :

1. **Qualité** : lance `uv run ruff check .`, `uv run mypy .` et `uv run pytest --cov`. Si quelque chose échoue, arrête-toi et montre-moi les erreurs : on ne clôture pas une étape cassée.
2. **Évaluation** : si `eval/questions.yaml` et le script d'évaluation existent, lance l'évaluation et récupère les scores.
3. **Métriques** : ajoute une entrée à `docs/metrics/history.json` (date, étape, nombre de tests, couverture, scores d'évaluation si disponibles, latence moyenne si disponible).
4. **Journal** : rédige `docs/journal/AAAA-MM-JJ-etape-NN-<slug>.md` avec :
   - Résumé (2-3 phrases)
   - Changements (fichiers et fonctionnalités)
   - Décisions et alternatives écartées
   - Tests ajoutés
   - Limites connues et prochaine étape
5. **ADR** : si une décision d'architecture importante a été prise pendant l'étape, crée une fiche dans `docs/adr/NNNN-<slug>.md` (contexte, décision, conséquences). Sinon, ne crée rien.
6. **Rapport** : si `scripts/build_report.py` existe, lance `uv run python scripts/build_report.py`.
7. **Commit** : propose-moi un message de commit au format Conventional Commits (ex. `feat: ...`, `chore: ...`). Ne commite pas toi-même : attends ma validation.

Montre-moi le journal rédigé avant de passer à l'étape 6, pour que je le relise.