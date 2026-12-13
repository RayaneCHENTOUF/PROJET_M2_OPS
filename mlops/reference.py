"""Jeu de référence pour la CI : les articles d'une journée et leurs vecteurs.

La CI (GitHub Actions) n'a accès ni à la base MySQL ni au cache d'embeddings.
On exporte donc une journée d'articles propres avec leurs vecteurs dans un
fichier versionné. La CI y évalue une configuration sans base et sans
télécharger le modèle d'embedding.
"""

from __future__ import annotations

import gzip
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy.engine import Engine

from .clustering import ResultatClustering
from .embeddings import vectoriser_articles
from .evaluation import Evaluation, Metriques, evaluer
from .pipeline import _resultat_methode, _taille_max, articles_recents, normaliser


@dataclass(frozen=True)
class ResultatHorsLigne:
    methode: str
    resultat: ResultatClustering
    evaluation: Evaluation


def exporter(
    engine: Engine,
    cache_dir: Path,
    modele: str,
    fin: datetime,
    heures: int,
    sortie: Path,
) -> int:
    """Écrit les articles de la fenêtre et leurs vecteurs bruts. Renvoie leur nombre."""
    articles = articles_recents(engine, fin, heures)
    if not articles:
        raise ValueError(f"aucun article dans les {heures} heures avant {fin:%Y-%m-%d %H:%M}")
    vecteurs = vectoriser_articles(articles, cache_dir, modele)
    contenu = {
        "fenetre_fin": fin.strftime("%Y-%m-%d %H:%M:%S"),
        "fenetre_heures": heures,
        "modele": modele,
        "exporte_le": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
        "articles": [
            {
                "id": str(article["id"]),
                "source": article["source"],
                "titre": article["titre"],
                "extrait": article.get("extrait") or "",
                "vecteur": [round(float(v), 6) for v in vecteurs[str(article["id"])]],
            }
            for article in articles
        ],
    }
    sortie.parent.mkdir(parents=True, exist_ok=True)
    # mtime=0 : le même contenu donne le même fichier (diff git stable).
    with open(sortie, "wb") as brut, gzip.GzipFile(fileobj=brut, mode="wb", mtime=0) as fichier:
        fichier.write(json.dumps(contenu, ensure_ascii=False).encode("utf-8"))
    return len(articles)


def charger(chemin: Path) -> dict:
    with gzip.open(chemin, "rt", encoding="utf-8") as fichier:
        contenu = json.load(fichier)
    if not contenu.get("articles"):
        raise ValueError(f"jeu de référence vide : {chemin}")
    return contenu


def evaluer_configuration(
    jeu: dict,
    configuration: dict,
    configuration_evaluation: dict,
) -> list[ResultatHorsLigne]:
    """Regroupe le jeu de référence avec `configuration` et applique les seuils.

    La règle de dérive n'est pas appliquée : elle compare des jours successifs,
    alors que la CI n'en voit qu'un.
    """
    modele = str(configuration["embedding"]["model"])
    if modele != jeu["modele"]:
        raise ValueError(
            f"le jeu de référence a été calculé avec {jeu['modele']} et la configuration"
            f" demande {modele} : régénérer le jeu (python -m mlops exporter-reference)"
        )
    articles = jeu["articles"]
    vecteurs = [article["vecteur"] for article in articles]
    if configuration["embedding"].get("normalize_embeddings", False):
        vecteurs = normaliser(vecteurs)
    sources = [article["source"] for article in articles]

    resultats = []
    for methode in configuration["comparison"]["methods"]:
        resultat = _resultat_methode(str(methode), vecteurs, configuration, sources)
        evaluation = evaluer(
            Metriques(
                nombre_articles=len(articles),
                nombre_themes=resultat.nombre_themes,
                part_bruit=resultat.part_bruit,
                silhouette=resultat.silhouette,
                taille_max=_taille_max(resultat.labels),
            ),
            configuration_evaluation,
        )
        resultats.append(ResultatHorsLigne(str(methode), resultat, evaluation))
    return resultats
