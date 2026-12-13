"""Pipeline reproductible du regroupement thématique."""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import yaml
from sqlalchemy import text
from sqlalchemy.engine import Engine

from collect.config import Config
from .clustering import (
    ResultatClustering,
    filtrer_par_sources,
    nommer_themes,
    regrouper_agglomeratif,
    regrouper_dbscan,
    regrouper_hdbscan,
    regrouper_kmeans,
)

from .embeddings import empreinte_texte, texte_article, vectoriser_articles
from .evaluation import (
    RECALE,
    Evaluation,
    Metriques,
    alertes_des_jours_precedents,
    charger_evaluation,
    evaluer,
)

# Méthodes qui acceptent le bruit : le filtre multi-sources ne s'applique qu'à
# elles. K-Means et Agglomerative affectent chaque article à un thème par
# construction ; leur retirer des thèmes fausserait la comparaison.
METHODES_AVEC_BRUIT = {"dbscan", "hdbscan"}


@dataclass(frozen=True)
class ResumeRun:
    run_id: str
    methode: str
    nombre_articles: int
    nombre_themes: int
    taille_mediane: float
    part_bruit: float
    silhouette: float
    verdict: str = ""
    motifs: tuple[str, ...] = ()


def _taille_max(labels: list[int]) -> int:
    tailles: dict[int, int] = {}
    for label in labels:
        if label != -1:
            tailles[label] = tailles.get(label, 0) + 1
    return max(tailles.values(), default=0)


def charger_configuration(chemin: Path) -> dict:
    contenu = yaml.safe_load(chemin.read_text(encoding="utf-8"))
    if not isinstance(contenu, dict):
        raise ValueError(f"configuration clustering invalide : {chemin}")
    return contenu


def articles_recents(engine: Engine, maintenant: datetime, heures: int) -> list[dict]:
    depuis = (maintenant - timedelta(hours=heures)).strftime("%Y-%m-%d %H:%M:%S")
    jusqu_a = maintenant.strftime("%Y-%m-%d %H:%M:%S")
    with engine.connect() as connexion:
        lignes = connexion.execute(
            text(
                "SELECT id, source, titre, extrait, publie_le, recupere_le "
                "FROM articles_propres "
                "WHERE COALESCE(publie_le, recupere_le) >= :depuis "
                "AND COALESCE(publie_le, recupere_le) <= :jusqua "
                "ORDER BY COALESCE(publie_le, recupere_le), id"
            ),
            {"depuis": depuis, "jusqua": jusqu_a},
        ).mappings()
        return [dict(ligne) for ligne in lignes]


def _hash_entree(articles: list[dict]) -> str:
    contenu = "\n".join(
        f"{article['id']}:{empreinte_texte(texte_article(article))}" for article in articles
    )
    return hashlib.sha256(contenu.encode("utf-8")).hexdigest()


def normaliser(vecteurs: list[list[float]]) -> list[list[float]]:
    """Ramène chaque vecteur à une norme 1 (distance euclidienne ~ distance cosinus).

    La normalisation est faite ici et non dans le cache : les vecteurs déjà
    calculés restent valides, quelle que soit la valeur de `normalize_embeddings`.
    """
    resultat = []
    for vecteur in vecteurs:
        norme = sum(valeur * valeur for valeur in vecteur) ** 0.5
        resultat.append([valeur / norme for valeur in vecteur] if norme else list(vecteur))
    return resultat


def _resultat_methode(
    methode: str,
    vecteurs: list[list[float]],
    configuration: dict,
    sources: Optional[list[str]] = None,
) -> ResultatClustering:
    resultat = _regrouper(methode, vecteurs, configuration)
    min_sources = int(configuration.get("filters", {}).get("min_sources", 1))
    if methode in METHODES_AVEC_BRUIT and sources is not None and min_sources > 1:
        resultat = filtrer_par_sources(resultat, sources, vecteurs, min_sources)
    return resultat


def _regrouper(
    methode: str,
    vecteurs: list[list[float]],
    configuration: dict,
) -> ResultatClustering:
    clustering = configuration["clustering"]
    comparison = configuration["comparison"]
    if methode == "kmeans":
        return regrouper_kmeans(
            vecteurs,
            min(int(clustering["n_clusters"]), len(vecteurs)),
            random_state=int(clustering["random_state"]),
            max_iter=int(clustering["max_iter"]),
        )
    if methode == "dbscan":
        parametres = comparison["dbscan"]
        return regrouper_dbscan(
            vecteurs,
            eps=float(parametres["eps"]),
            min_samples=int(parametres["min_samples"]),
        )
    if methode == "hdbscan":
        parametres = comparison["hdbscan"]
        min_samples = parametres.get("min_samples")
        return regrouper_hdbscan(
            vecteurs,
            min_cluster_size=int(parametres["min_cluster_size"]),
            min_samples=None if min_samples is None else int(min_samples),
        )
    if methode == "agglomerative":
        parametres = comparison["agglomerative"]
        return regrouper_agglomeratif(
            vecteurs,
            min(int(parametres["n_clusters"]), len(vecteurs)),
            linkage=str(parametres["linkage"]),
        )
    raise ValueError(f"méthode de clustering inconnue : {methode}")


def _enregistrer_run(
    engine: Engine,
    run_id: str,
    methode: str,
    articles: list[dict],
    resultat: ResultatClustering,
    configuration: dict,
    demarre_le: datetime,
    termine_le: datetime,
    fenetre_debut: datetime,
    fenetre_fin: datetime,
    evaluation: Evaluation,
    configuration_evaluation: dict,
) -> None:
    parametres = json.dumps(
        {
            "clustering": configuration["clustering"],
            "evaluation": configuration_evaluation,
            "comparison": configuration["comparison"],
            "filters": configuration.get("filters", {}),
            "normalize_embeddings": configuration["embedding"].get("normalize_embeddings", False),
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    modele = str(configuration["embedding"]["model"])
    version = str(configuration["embedding"].get("version", "inconnue"))
    tailles: dict[int, int] = {}
    for label in resultat.labels:
        if label != -1:
            tailles[label] = tailles.get(label, 0) + 1
    noms = nommer_themes(articles, resultat.labels, int(configuration["naming"]["top_terms"]))

    with engine.begin() as connexion:
        connexion.execute(
            text(
                "INSERT INTO runs (id, demarre_le, termine_le, fenetre_debut, fenetre_fin,"
                " nombre_articles, hash_entree, modele, version_modele, methode, parametres,"
                " nombre_themes, taille_mediane, part_bruit, silhouette,"
                " taille_max, verdict, motifs, alertes)"
                " VALUES (:id, :demarre, :termine, :debut, :fin, :nombre, :hash, :modele,"
                " :version, :methode, :parametres, :themes, :mediane, :bruit, :silhouette,"
                " :taille_max, :verdict, :motifs, :alertes)"
            ),
            {
                "id": run_id,
                "demarre": demarre_le.strftime("%Y-%m-%d %H:%M:%S"),
                "termine": termine_le.strftime("%Y-%m-%d %H:%M:%S"),
                "debut": fenetre_debut.strftime("%Y-%m-%d %H:%M:%S"),
                "fin": fenetre_fin.strftime("%Y-%m-%d %H:%M:%S"),
                "nombre": len(articles),
                "hash": _hash_entree(articles),
                "modele": modele,
                "version": version,
                "methode": methode,
                "parametres": parametres,
                "themes": resultat.nombre_themes,
                "mediane": resultat.taille_mediane,
                "bruit": resultat.part_bruit,
                "silhouette": resultat.silhouette,
                "taille_max": max(tailles.values(), default=0),
                "verdict": evaluation.verdict,
                "motifs": " ; ".join(evaluation.motifs) or None,
                "alertes": ",".join(evaluation.alertes) or None,
            },
        )
        # Un run recalé garde sa trace et ses métriques, mais ne touche pas aux
        # thèmes en base.
        if evaluation.verdict == RECALE:
            return
        for label, taille in sorted(tailles.items()):
            theme_id = f"{run_id}-theme-{label}"
            connexion.execute(
                text(
                    "INSERT INTO themes (id, run_id, numero, nom, taille)"
                    " VALUES (:id, :run, :numero, :nom, :taille)"
                ),
                {
                    "id": theme_id,
                    "run": run_id,
                    "numero": label,
                    "nom": noms.get(label, f"Thème {label + 1}"),
                    "taille": taille,
                },
            )
        for article, label in zip(articles, resultat.labels):
            theme_id = None if label == -1 else f"{run_id}-theme-{label}"
            connexion.execute(
                text(
                    "INSERT INTO articles_themes (run_id, article_id, theme_id, label)"
                    " VALUES (:run, :article, :theme, :label)"
                ),
                {"run": run_id, "article": article["id"], "theme": theme_id, "label": label},
            )


def executer_clustering(
    cfg: Config,
    engine: Engine,
    configuration_path: Path,
    maintenant: Optional[datetime] = None,
    evaluation_path: Optional[Path] = None,
) -> list[ResumeRun]:
    maintenant = (maintenant or datetime.now(timezone.utc)).replace(microsecond=0)
    configuration = charger_configuration(configuration_path)
    configuration_evaluation = charger_evaluation(
        evaluation_path or configuration_path.with_name("evaluation.yaml")
    )
    jours_derive = int(configuration_evaluation["derive"]["jours_consecutifs"])
    heures = int(configuration["window_hours"])
    articles = articles_recents(engine, maintenant, heures)
    if not articles:
        raise ValueError(f"aucun article propre dans les dernières {heures} heures")

    modele = str(configuration["embedding"]["model"])
    cache = cfg.dossier_bruts.parent / "cache" / "embeddings"
    vecteurs_par_id = vectoriser_articles(articles, cache, modele)
    vecteurs = [vecteurs_par_id[str(article["id"])] for article in articles]
    if configuration["embedding"].get("normalize_embeddings", False):
        vecteurs = normaliser(vecteurs)
    sources = [str(article.get("source") or "") for article in articles]
    methodes = configuration["comparison"]["methods"]
    resumes = []
    for methode in methodes:
        demarre = datetime.now(timezone.utc).replace(microsecond=0)
        resultat = _resultat_methode(str(methode), vecteurs, configuration, sources)
        termine = datetime.now(timezone.utc).replace(microsecond=0)
        run_id = f"{termine.strftime('%Y%m%dT%H%M%SZ')}-{methode}-{uuid.uuid4().hex[:8]}"
        evaluation = evaluer(
            Metriques(
                nombre_articles=len(articles),
                nombre_themes=resultat.nombre_themes,
                part_bruit=resultat.part_bruit,
                silhouette=resultat.silhouette,
                taille_max=_taille_max(resultat.labels),
            ),
            configuration_evaluation,
            alertes_des_jours_precedents(engine, str(methode), maintenant, jours_derive),
        )
        _enregistrer_run(
            engine,
            run_id,
            str(methode),
            articles,
            resultat,
            configuration,
            demarre,
            termine,
            maintenant - timedelta(hours=heures),
            maintenant,
            evaluation,
            configuration_evaluation,
        )
        resumes.append(
            ResumeRun(
                run_id,
                str(methode),
                len(articles),
                resultat.nombre_themes,
                resultat.taille_mediane,
                resultat.part_bruit,
                resultat.silhouette,
                evaluation.verdict,
                tuple(evaluation.motifs),
            )
        )
    return resumes
