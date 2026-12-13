"""Évaluation d'un run de regroupement : seuils, verdict et règle de dérive."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

import yaml
from sqlalchemy import text
from sqlalchemy.engine import Engine

CANDIDAT = "candidat"
REVUE = "revue"
RECALE = "recale"

# Libellés lisibles des contrôles, pour les motifs enregistrés sur le run.
_LIBELLES = {
    "nombre_articles_min": "articles",
    "nombre_themes_min": "thèmes",
    "part_bruit_max": "bruit",
    "part_plus_gros_theme_max": "plus gros thème",
    "silhouette_min": "silhouette",
}


@dataclass(frozen=True)
class Metriques:
    nombre_articles: int
    nombre_themes: int
    part_bruit: float
    silhouette: float
    taille_max: int

    @property
    def part_plus_gros_theme(self) -> float:
        return self.taille_max / self.nombre_articles if self.nombre_articles else 0.0


@dataclass(frozen=True)
class Evaluation:
    verdict: str
    motifs: list[str]
    alertes: list[str]


def charger_evaluation(chemin: Path) -> dict:
    contenu = yaml.safe_load(chemin.read_text(encoding="utf-8"))
    if not isinstance(contenu, dict):
        raise ValueError(f"configuration d'évaluation invalide : {chemin}")
    for cle in ("refus", "vigilance", "derive"):
        if not isinstance(contenu.get(cle), dict):
            raise ValueError(f"section « {cle} » manquante dans {chemin}")
    return contenu


def _valeur(metriques: Metriques, cle: str) -> float:
    if cle == "nombre_articles_min":
        return metriques.nombre_articles
    if cle == "nombre_themes_min":
        return metriques.nombre_themes
    if cle == "part_bruit_max":
        return metriques.part_bruit
    if cle == "part_plus_gros_theme_max":
        return metriques.part_plus_gros_theme
    if cle == "silhouette_min":
        return metriques.silhouette
    raise ValueError(f"seuil inconnu : {cle}")


def _formater(cle: str, valeur: float) -> str:
    if cle.startswith("part_"):
        return f"{valeur:.1%}"
    if cle == "silhouette_min":
        return f"{valeur:.3f}"
    return str(int(valeur))


def controles_franchis(metriques: Metriques, seuils: dict) -> list[tuple[str, str]]:
    """Renvoie (clé, message) pour chaque seuil franchi."""
    franchis = []
    for cle, seuil in seuils.items():
        valeur = _valeur(metriques, cle)
        seuil = float(seuil)
        if cle.endswith("_min") and valeur < seuil:
            sens = "<"
        elif cle.endswith("_max") and valeur > seuil:
            sens = ">"
        else:
            continue
        message = (
            f"{_LIBELLES[cle]} {_formater(cle, valeur)} {sens} {_formater(cle, seuil)}"
        )
        franchis.append((cle, message))
    return franchis


def alertes_des_jours_precedents(
    engine: Engine,
    methode: str,
    maintenant: datetime,
    jours: int,
) -> list[set[str]]:
    """Pour chacun des `jours - 1` jours précédents, l'union des alertes des runs de la méthode."""
    debut_du_jour = maintenant.replace(hour=0, minute=0, second=0, microsecond=0)
    resultat = []
    with engine.connect() as connexion:
        for decalage in range(1, jours):
            debut = debut_du_jour - timedelta(days=decalage)
            fin = debut + timedelta(days=1)
            lignes = connexion.execute(
                text(
                    "SELECT alertes FROM runs WHERE methode = :methode"
                    " AND fenetre_fin >= :debut AND fenetre_fin < :fin"
                ),
                {
                    "methode": methode,
                    "debut": debut.strftime("%Y-%m-%d %H:%M:%S"),
                    "fin": fin.strftime("%Y-%m-%d %H:%M:%S"),
                },
            )
            alertes: set[str] = set()
            for (valeur,) in lignes:
                if valeur:
                    alertes.update(a for a in valeur.split(",") if a)
            resultat.append(alertes)
    return resultat


def evaluer(
    metriques: Metriques,
    configuration: dict,
    alertes_precedentes: Optional[list[set[str]]] = None,
) -> Evaluation:
    """Donne le verdict d'un run.

    `alertes_precedentes` : alertes de vigilance des jours précédents, du plus
    récent au plus ancien (voir `alertes_des_jours_precedents`).
    """
    refus = controles_franchis(metriques, configuration["refus"])
    vigilance = controles_franchis(metriques, configuration["vigilance"])
    alertes = [cle for cle, _ in vigilance]

    if refus:
        return Evaluation(RECALE, [message for _, message in refus], alertes)

    jours = int(configuration["derive"]["jours_consecutifs"])
    persistantes = set(alertes)
    precedentes = alertes_precedentes or []
    if len(precedentes) < jours - 1:
        persistantes = set()
    for alertes_jour in precedentes[: jours - 1]:
        persistantes &= alertes_jour

    if persistantes:
        motifs = [
            f"dérive : {message} depuis {jours} jours"
            for cle, message in vigilance
            if cle in persistantes
        ]
        return Evaluation(REVUE, motifs, alertes)
    return Evaluation(CANDIDAT, [], alertes)
