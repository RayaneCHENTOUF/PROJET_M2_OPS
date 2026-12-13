"""Vectorisation des articles propres avec cache persistant."""

from __future__ import annotations

import hashlib
import json
import logging
import re
from pathlib import Path
from typing import Callable, Optional, Sequence

log = logging.getLogger("mlops.embeddings")

Encodeur = Callable[[list[str]], object]


def texte_article(article: dict) -> str:
    """Construit le texte envoyé au modèle à partir des champs publiables."""
    titre = str(article.get("titre") or "").strip()
    extrait = str(article.get("extrait") or "").strip()
    return f"{titre}\n{extrait}".strip()


def empreinte_texte(texte: str) -> str:
    """Retourne une empreinte stable du texte vectorisé."""
    return hashlib.sha256(texte.encode("utf-8")).hexdigest()


def _nom_modele(modele: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", modele).strip("_") or "modele"


def _chemin_cache(dossier: Path, modele: str, article_id: str) -> Path:
    return dossier / _nom_modele(modele) / f"{article_id}.json"


def _liste_vecteurs(resultat: object) -> list[list[float]]:
    """Convertit les sorties courantes des encodeurs en listes JSON."""
    if hasattr(resultat, "tolist"):
        resultat = resultat.tolist()
    return [[float(valeur) for valeur in vecteur] for vecteur in resultat]  # type: ignore[union-attr]


def _charger_cache(chemin: Path, empreinte: str, modele: str) -> Optional[list[float]]:
    try:
        contenu = json.loads(chemin.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if contenu.get("modele") != modele or contenu.get("empreinte_texte") != empreinte:
        return None
    vecteur = contenu.get("vecteur")
    if not isinstance(vecteur, list) or not vecteur:
        return None
    return [float(valeur) for valeur in vecteur]


def _ecrire_cache(chemin: Path, modele: str, empreinte: str, vecteur: list[float]) -> None:
    chemin.parent.mkdir(parents=True, exist_ok=True)
    temporaire = chemin.with_suffix(".tmp")
    temporaire.write_text(
        json.dumps(
            {"modele": modele, "empreinte_texte": empreinte, "vecteur": vecteur},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    temporaire.replace(chemin)


def vectoriser_articles(
    articles: Sequence[dict],
    cache_dir: Path,
    modele: str,
    encodeur: Optional[Encodeur] = None,
) -> dict[str, list[float]]:
    """Vectorise les articles et réutilise les vecteurs valides du cache.

    `encodeur` est injectable pour les tests. En production, l'encodeur par défaut
    charge `SentenceTransformer` uniquement lorsqu'une vectorisation est nécessaire.
    """
    resultats: dict[str, list[float]] = {}
    a_calculer: list[tuple[str, str, str, Path]] = []

    for article in articles:
        article_id = str(article["id"])
        texte = texte_article(article)
        empreinte = empreinte_texte(texte)
        chemin = _chemin_cache(cache_dir, modele, article_id)
        vecteur = _charger_cache(chemin, empreinte, modele) if chemin.exists() else None
        if vecteur is not None:
            resultats[article_id] = vecteur
        else:
            a_calculer.append((article_id, texte, empreinte, chemin))

    if not a_calculer:
        return resultats

    if encodeur is None:
        from sentence_transformers import SentenceTransformer

        encodeur = SentenceTransformer(modele).encode

    vecteurs = _liste_vecteurs(encodeur([texte for _, texte, _, _ in a_calculer]))
    if len(vecteurs) != len(a_calculer):
        raise ValueError(
            f"l'encodeur a produit {len(vecteurs)} vecteurs pour {len(a_calculer)} articles"
        )

    for (article_id, _, empreinte, chemin), vecteur in zip(a_calculer, vecteurs):
        _ecrire_cache(chemin, modele, empreinte, vecteur)
        resultats[article_id] = vecteur

    log.info(
        "vectorisation articles=%d cache=%d calcules=%d modele=%s",
        len(articles),
        len(articles) - len(a_calculer),
        len(a_calculer),
        modele,
    )
    return resultats
