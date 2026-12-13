"""Relecture humaine d'un échantillon d'articles : sont-ils dans le bon thème ?"""

from __future__ import annotations

import random
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Optional

from sqlalchemy import text
from sqlalchemy.engine import Engine


@dataclass(frozen=True)
class ArticleARelire:
    article_id: str
    theme_id: str
    theme: str
    source: str
    titre: str


@dataclass(frozen=True)
class Bilan:
    run_id: str
    relus: int
    bien_places: int

    @property
    def part_bien_places(self) -> float:
        return self.bien_places / self.relus if self.relus else 0.0


def dernier_run_relisible(engine: Engine, methode: str) -> Optional[str]:
    """Dernier run de la méthode qui a écrit des thèmes (donc non recalé)."""
    with engine.connect() as connexion:
        return connexion.execute(
            text(
                "SELECT id FROM runs WHERE methode = :methode"
                " AND (verdict IS NULL OR verdict <> 'recale') AND nombre_themes > 0"
                " ORDER BY termine_le DESC, id DESC LIMIT 1"
            ),
            {"methode": methode},
        ).scalar()


def tirer_echantillon(
    engine: Engine,
    run_id: str,
    taille: int,
    graine: Optional[int] = None,
) -> list[ArticleARelire]:
    """Tire au hasard `taille` articles placés dans un thème par le run."""
    with engine.connect() as connexion:
        lignes = connexion.execute(
            text(
                "SELECT a.article_id, a.theme_id, t.nom, p.source, p.titre"
                " FROM articles_themes a"
                " JOIN themes t ON t.id = a.theme_id"
                " JOIN articles_propres p ON p.id = a.article_id"
                " WHERE a.run_id = :run AND a.theme_id IS NOT NULL"
                " ORDER BY a.article_id"
            ),
            {"run": run_id},
        ).all()
    articles = [ArticleARelire(str(l[0]), l[1], l[2], l[3] or "", l[4] or "") for l in lignes]
    return random.Random(graine).sample(articles, min(taille, len(articles)))


def enregistrer_relecture(
    engine: Engine,
    run_id: str,
    jugements: list[tuple[ArticleARelire, bool]],
    relu_par: str,
) -> Bilan:
    relu_le = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    with engine.begin() as connexion:
        for article, bien_place in jugements:
            connexion.execute(
                text(
                    "INSERT INTO relectures (id, run_id, article_id, theme_id, bien_place,"
                    " relu_le, relu_par) VALUES (:id, :run, :article, :theme, :bien,"
                    " :le, :par)"
                ),
                {
                    "id": uuid.uuid4().hex,
                    "run": run_id,
                    "article": article.article_id,
                    "theme": article.theme_id,
                    "bien": 1 if bien_place else 0,
                    "le": relu_le,
                    "par": relu_par,
                },
            )
    return Bilan(run_id, len(jugements), sum(1 for _, bien in jugements if bien))


def relire(
    echantillon: list[ArticleARelire],
    demander: Callable[[str], str],
    afficher: Callable[[str], None] = print,
) -> list[tuple[ArticleARelire, bool]]:
    """Pose la question pour chaque article. « q » arrête la relecture."""
    jugements = []
    for rang, article in enumerate(echantillon, start=1):
        afficher(f"\n[{rang}/{len(echantillon)}] Thème : {article.theme}")
        afficher(f"        ({article.source}) {article.titre}")
        while True:
            reponse = demander("Bien placé ? [o]ui / [n]on / [q]uitter : ").strip().lower()
            if reponse in {"o", "n", "q"}:
                break
        if reponse == "q":
            break
        jugements.append((article, reponse == "o"))
    return jugements
