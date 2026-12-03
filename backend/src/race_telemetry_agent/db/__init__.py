"""Accès à PostgreSQL : moteur applicatif (`db.engine`), schéma de référence (`db.schema`),
bornes (`db.bounds`), amorçage et migrations.

Ce fichier n'importe rien : charger `db.schema` ou `db.bounds` (définitions statiques, utilisées
par le pipeline) ne doit pas charger le moteur ni la configuration.
"""
