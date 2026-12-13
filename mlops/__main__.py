"""Commandes du pipeline MLOps."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from collect import db
from collect.config import RACINE, Config
from sqlalchemy import text

from .pipeline import executer_clustering


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m mlops")
    subparsers = parser.add_subparsers(dest="commande", required=True)
    cluster = subparsers.add_parser("cluster", help="compare les méthodes de regroupement")
    cluster.add_argument(
        "--config",
        type=Path,
        default=RACINE / "config" / "clustering.yaml",
        help="fichier de configuration du clustering",
    )
    runs = subparsers.add_parser("runs", help="affiche les derniers runs de clustering")
    runs.add_argument("--limit", type=int, default=10)
    args = parser.parse_args(argv)

    cfg = Config.depuis_env()
    engine = db.moteur(cfg.database_url)
    db.migrer(engine, cfg.dossier_migrations)

    if args.commande == "cluster":
        try:
            resumes = executer_clustering(cfg, engine, args.config)
        except (OSError, KeyError, ValueError) as erreur:
            print(f"Erreur clustering : {erreur}", file=sys.stderr)
            return 1
        print("Methode       Articles  Themes  Mediane  Bruit   Silhouette  Run")
        for resume in resumes:
            print(
                f"{resume.methode:<13} {resume.nombre_articles:>8}  "
                f"{resume.nombre_themes:>6}  {resume.taille_mediane:>7.1f}  "
                f"{resume.part_bruit:>6.1%}  {resume.silhouette:>10.3f}  {resume.run_id}"
            )
        return 0
    if args.commande == "runs":
        if args.limit < 1:
            print("--limit doit être positif", file=sys.stderr)
            return 1
        with engine.connect() as connexion:
            lignes = connexion.execute(
                text(
                    "SELECT id, methode, nombre_articles, nombre_themes, taille_mediane,"
                    " part_bruit, silhouette FROM runs ORDER BY termine_le DESC, id DESC LIMIT :limite"
                ),
                {"limite": args.limit},
            )
            print("Methode       Articles  Themes  Mediane  Bruit   Silhouette  Run")
            for ligne in lignes:
                print(
                    f"{ligne.methode:<13} {ligne.nombre_articles:>8}  "
                    f"{ligne.nombre_themes:>6}  {ligne.taille_mediane:>7.1f}  "
                    f"{ligne.part_bruit:>6.1%}  {ligne.silhouette:>10.3f}  {ligne.id}"
                )
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
