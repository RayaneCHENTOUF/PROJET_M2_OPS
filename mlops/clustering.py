"""Regroupement des vecteurs d'articles et métriques de base."""

from __future__ import annotations

import os
from dataclasses import dataclass
from statistics import median
from typing import Sequence

os.environ.setdefault("LOKY_MAX_CPU_COUNT", "1")

_MOTS_VIDES_FR = {
    "avec", "dans", "de", "des", "du", "elle", "elles", "en", "est", "et",
    "leur", "leurs", "mais", "meme", "moins", "notre", "nous", "par", "pas",
    "pour", "plus", "qui", "que", "quel", "quelle", "quelles", "quels", "sans",
    "ses", "son", "sont", "sur", "tous", "tout", "une", "vos", "vous", "les",
    "aux", "cette", "ces", "cet", "comme", "apres", "avant",
    # Verbes et mots très courants qui sortaient en tête des noms de thèmes
    "ont", "ete", "etre", "avait", "avaient", "avoir", "fait", "faire", "peut",
    "doit", "selon", "encore", "deja", "aussi", "tres", "bien", "ans", "annee",
    "depuis", "entre", "contre", "lors", "chez", "sous", "vers", "ainsi",
    "il", "ils", "on", "se", "sa", "ce", "au", "la", "le", "un", "ne", "ou",
    "dont", "quand", "alors", "faut", "veut", "va", "vont", "sera", "seront",
    # Jours, mois et repères temporels
    "lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche",
    "janvier", "fevrier", "mars", "avril", "mai", "juin", "juillet", "aout",
    "septembre", "octobre", "novembre", "decembre", "hier", "aujourd", "hui",
    "demain", "soir", "matin", "semaine", "jour", "jours",
    # Rubriques de presse, sans rapport avec le sujet
    "direct", "replay", "video", "images", "photos", "info", "infos", "exclusif",
    "entretien", "analyse", "reportage", "temoignage", "temoignages", "appel",
}


@dataclass(frozen=True)
class ResultatClustering:
    labels: list[int]
    nombre_themes: int
    taille_mediane: float
    part_bruit: float
    silhouette: float


def nommer_themes(
    articles: Sequence[dict],
    labels: Sequence[int],
    top_terms: int = 3,
) -> dict[int, str]:
    """Nomme chaque groupe avec ses termes TF-IDF les plus discriminants."""
    if len(articles) != len(labels):
        raise ValueError("un label est nécessaire pour chaque article")
    if top_terms < 1:
        raise ValueError("top_terms doit être positif")

    textes = [
        f"{article.get('titre') or ''} {article.get('extrait') or ''}"
        for article in articles
    ]
    from sklearn.feature_extraction.text import TfidfVectorizer

    vectoriseur = TfidfVectorizer(
        lowercase=True,
        strip_accents="unicode",
        stop_words=list(_MOTS_VIDES_FR),
        ngram_range=(1, 2),
        token_pattern=r"(?u)\b[\wÀ-ÿ]{3,}\b",
    )
    matrice = vectoriseur.fit_transform(textes)
    termes = vectoriseur.get_feature_names_out()
    noms: dict[int, str] = {}
    for label in sorted(set(labels)):
        if label == -1:
            continue
        indices = [index for index, valeur in enumerate(labels) if valeur == label]
        sous_matrice = matrice[indices]
        scores = sous_matrice.mean(axis=0).A1
        # Un terme doit apparaître dans au moins 2 articles du groupe : un mot
        # propre à un seul titre ne décrit pas le thème.
        presences = (sous_matrice > 0).sum(axis=0).A1
        minimum = min(2, len(indices))
        candidats = sorted(
            zip(scores, presences, termes),
            key=lambda valeur: (-float(valeur[0]), valeur[2]),
        )
        selection = [
            terme for score, presence, terme in candidats if score > 0 and presence >= minimum
        ][:top_terms]
        noms[label] = " · ".join(selection).title() if selection else f"Thème {label + 1}"
    return noms


def _matrice(vecteurs: Sequence[Sequence[float]]) -> list[list[float]]:
    matrice = [[float(valeur) for valeur in vecteur] for vecteur in vecteurs]
    if not matrice:
        raise ValueError("au moins un vecteur est nécessaire")
    dimension = len(matrice[0])
    if dimension == 0 or any(len(vecteur) != dimension for vecteur in matrice):
        raise ValueError("les vecteurs doivent avoir une dimension identique et non vide")
    return matrice


def _metriques(labels: list[int], matrice: list[list[float]]) -> ResultatClustering:
    groupes: dict[int, int] = {}
    bruit = 0
    indices_sans_bruit = []
    for index, label in enumerate(labels):
        if label == -1:
            bruit += 1
        else:
            groupes[label] = groupes.get(label, 0) + 1
            indices_sans_bruit.append(index)

    tailles = list(groupes.values())
    silhouette = 0.0
    if len(groupes) >= 2 and len(indices_sans_bruit) > len(groupes):
        from sklearn.metrics import silhouette_score

        matrice_sans_bruit = [matrice[index] for index in indices_sans_bruit]
        labels_sans_bruit = [labels[index] for index in indices_sans_bruit]
        silhouette = float(silhouette_score(matrice_sans_bruit, labels_sans_bruit))

    return ResultatClustering(
        labels=labels,
        nombre_themes=len(groupes),
        taille_mediane=float(median(tailles)) if tailles else 0.0,
        part_bruit=bruit / len(labels),
        silhouette=silhouette,
    )


def regrouper_kmeans(
    vecteurs: Sequence[Sequence[float]],
    n_clusters: int,
    random_state: int = 42,
    max_iter: int = 300,
) -> ResultatClustering:
    """Regroupe les vecteurs par K-Means avec un nombre de thèmes fixé."""
    matrice = _matrice(vecteurs)
    if n_clusters < 1 or n_clusters > len(matrice):
        raise ValueError("n_clusters doit être compris entre 1 et le nombre de vecteurs")

    from sklearn.cluster import KMeans

    modele = KMeans(
        n_clusters=n_clusters,
        random_state=random_state,
        max_iter=max_iter,
        n_init=10,
    )
    labels = [int(label) for label in modele.fit_predict(matrice)]
    return _metriques(labels, matrice)


def regrouper_dbscan(
    vecteurs: Sequence[Sequence[float]],
    eps: float = 0.5,
    min_samples: int = 2,
) -> ResultatClustering:
    """Regroupe les vecteurs sans fixer le nombre de thèmes et accepte le bruit."""
    matrice = _matrice(vecteurs)
    if eps <= 0 or min_samples < 1:
        raise ValueError("eps doit être positif et min_samples au moins égal à 1")

    from sklearn.cluster import DBSCAN

    modele = DBSCAN(eps=eps, min_samples=min_samples)
    labels = [int(label) for label in modele.fit_predict(matrice)]
    return _metriques(labels, matrice)


def regrouper_agglomeratif(
    vecteurs: Sequence[Sequence[float]],
    n_clusters: int,
    linkage: str = "ward",
) -> ResultatClustering:
    """Regroupe les vecteurs par classification hiérarchique agglomérative."""
    matrice = _matrice(vecteurs)
    if n_clusters < 1 or n_clusters > len(matrice):
        raise ValueError("n_clusters doit être compris entre 1 et le nombre de vecteurs")
    if linkage not in {"ward", "complete", "average", "single"}:
        raise ValueError("linkage doit être ward, complete, average ou single")

    from sklearn.cluster import AgglomerativeClustering

    modele = AgglomerativeClustering(n_clusters=n_clusters, linkage=linkage)
    labels = [int(label) for label in modele.fit_predict(matrice)]
    return _metriques(labels, matrice)


def regrouper_hdbscan(
    vecteurs: Sequence[Sequence[float]],
    min_cluster_size: int = 3,
    min_samples: int | None = None,
) -> ResultatClustering:
    """Regroupe par densité sans seuil fixe : s'adapte à chaque journée, accepte le bruit."""
    matrice = _matrice(vecteurs)
    if min_cluster_size < 2:
        raise ValueError("min_cluster_size doit être au moins égal à 2")
    if min_samples is not None and min_samples < 1:
        raise ValueError("min_samples doit être au moins égal à 1")

    from sklearn.cluster import HDBSCAN

    if len(matrice) < min_cluster_size:
        return _metriques([-1] * len(matrice), matrice)
    modele = HDBSCAN(min_cluster_size=min_cluster_size, min_samples=min_samples, copy=True)
    labels = [int(label) for label in modele.fit_predict(matrice)]
    return _metriques(labels, matrice)


def filtrer_par_sources(
    resultat: ResultatClustering,
    sources: Sequence[str],
    vecteurs: Sequence[Sequence[float]],
    min_sources: int,
) -> ResultatClustering:
    """Renvoie au bruit les thèmes couverts par moins de `min_sources` sources distinctes.

    Un sujet repris par un seul média n'est pas un thème de revue de presse.
    Les numéros de thèmes restants sont renumérotés à partir de 0.
    """
    if len(sources) != len(resultat.labels):
        raise ValueError("une source est nécessaire pour chaque article")
    if min_sources <= 1:
        return resultat

    sources_par_theme: dict[int, set[str]] = {}
    for label, source in zip(resultat.labels, sources):
        if label != -1:
            sources_par_theme.setdefault(label, set()).add(source)
    gardes = sorted(label for label, ens in sources_par_theme.items() if len(ens) >= min_sources)
    renumerotation = {ancien: nouveau for nouveau, ancien in enumerate(gardes)}
    labels = [renumerotation.get(label, -1) for label in resultat.labels]
    return _metriques(labels, _matrice(vecteurs))
