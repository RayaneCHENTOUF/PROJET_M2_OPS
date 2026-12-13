"""Commandes du pipeline MLOps.

    python -m mlops cluster       regroupe, évalue et enregistre les runs
    python -m mlops runs          derniers runs avec leur verdict
    python -m mlops relire        relit un échantillon d'articles du dernier run
    python -m mlops relectures    bilan des relectures enregistrées
"""

from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

from collect import db
from collect.config import RACINE, Config
from sqlalchemy import text

from .evaluation import RECALE, charger_evaluation
from .pipeline import charger_configuration, executer_clustering
from .relecture import (
    dernier_run_relisible,
    enregistrer_relecture,
    relire,
    tirer_echantillon,
)

CONFIG_CLUSTERING = RACINE / "config" / "clustering.yaml"
CONFIG_EVALUATION = RACINE / "config" / "evaluation.yaml"
ENTETE = "Methode        Articles  Themes  Mediane  Bruit   Silhouette  Verdict   Run"


def _ligne(methode, articles, themes, mediane, bruit, silhouette, verdict, run_id) -> str:
    return (
        f"{methode:<13} {articles:>9}  {themes:>6}  {mediane:>7.1f}  "
        f"{bruit:>6.1%}  {silhouette:>10.3f}  {verdict or '-':<8}  {run_id}"
    )


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m mlops")
    subparsers = parser.add_subparsers(dest="commande", required=True)

    cluster = subparsers.add_parser("cluster", help="regroupe, évalue et enregistre les runs")
    cluster.add_argument("--config", type=Path, default=CONFIG_CLUSTERING)
    cluster.add_argument("--evaluation", type=Path, default=CONFIG_EVALUATION)

    runs = subparsers.add_parser("runs", help="affiche les derniers runs et leur verdict")
    runs.add_argument("--limit", type=int, default=10)

    relecture = subparsers.add_parser("relire", help="relit un échantillon d'articles")
    relecture.add_argument("--run", help="identifiant du run (défaut : dernier run principal)")
    relecture.add_argument("--taille", type=int, help="nombre d'articles (défaut : evaluation.yaml)")
    relecture.add_argument("--graine", type=int, help="graine du tirage, pour le rejouer")
    relecture.add_argument("--par", default=None, help="nom du relecteur")

    bilan = subparsers.add_parser("relectures", help="bilan des relectures enregistrées")
    bilan.add_argument("--limit", type=int, default=10)

    args = parser.parse_args(argv)

    cfg = Config.depuis_env()
    engine = db.moteur(cfg.database_url)
    db.migrer(engine, cfg.dossier_migrations)

    if args.commande == "cluster":
        try:
            resumes = executer_clustering(
                cfg, engine, args.config, evaluation_path=args.evaluation
            )
        except (OSError, KeyError, ValueError) as erreur:
            print(f"Erreur clustering : {erreur}", file=sys.stderr)
            return 1
        print(ENTETE)
        for r in resumes:
            print(_ligne(r.methode, r.nombre_articles, r.nombre_themes, r.taille_mediane,
                         r.part_bruit, r.silhouette, r.verdict, r.run_id))
            for motif in r.motifs:
                print(f"{'':>15}↳ {motif}")
        # Un run recalé n'est pas une panne : il est tracé, ses thèmes ne sont
        # pas écrits, et la tâche Airflow continue (le rapport qualité doit
        # partir quand même). Seul le run principal est signalé.
        principale = str(charger_configuration(args.config)["clustering"]["method"])
        if any(r.methode == principale and r.verdict == RECALE for r in resumes):
            print(f"\nAttention : le run principal ({principale}) est recalé, "
                  "ses thèmes ne sont pas écrits en base.", file=sys.stderr)
        return 0

    if args.commande == "runs":
        if args.limit < 1:
            print("--limit doit être positif", file=sys.stderr)
            return 1
        with engine.connect() as connexion:
            lignes = connexion.execute(
                text(
                    "SELECT id, methode, nombre_articles, nombre_themes, taille_mediane,"
                    " part_bruit, silhouette, verdict, motifs FROM runs"
                    " ORDER BY termine_le DESC, id DESC LIMIT :limite"
                ),
                {"limite": args.limit},
            ).all()
        print(ENTETE)
        for l in lignes:
            print(_ligne(l.methode, l.nombre_articles, l.nombre_themes, l.taille_mediane,
                         l.part_bruit, l.silhouette, l.verdict, l.id))
            if l.motifs:
                for motif in l.motifs.split(" ; "):
                    print(f"{'':>15}↳ {motif}")
        return 0

    if args.commande == "relire":
        evaluation = charger_evaluation(CONFIG_EVALUATION)
        echantillon_cfg = evaluation.get("echantillon", {})
        taille = args.taille or int(echantillon_cfg.get("taille", 10))
        minimum = float(echantillon_cfg.get("part_bien_places_min", 0.7))
        methode = str(charger_configuration(CONFIG_CLUSTERING)["clustering"]["method"])
        run_id = args.run or dernier_run_relisible(engine, methode)
        if not run_id:
            print(f"Aucun run « {methode} » avec des thèmes à relire.", file=sys.stderr)
            return 1
        echantillon = tirer_echantillon(engine, run_id, taille, args.graine)
        if not echantillon:
            print(f"Le run {run_id} n'a aucun article placé dans un thème.", file=sys.stderr)
            return 1
        print(f"Run {run_id} : {len(echantillon)} articles à relire.")
        jugements = relire(echantillon, input)
        if not jugements:
            print("Aucun jugement : rien n'est enregistré.")
            return 1
        relu_par = args.par or getpass.getuser()
        resultat = enregistrer_relecture(engine, run_id, jugements, relu_par)
        statut = "suffisant" if resultat.part_bien_places >= minimum else "INSUFFISANT"
        print(
            f"\n{resultat.bien_places}/{resultat.relus} bien placés "
            f"({resultat.part_bien_places:.0%}, seuil {minimum:.0%}) : {statut}. "
            f"Relecture enregistrée par {relu_par}."
        )
        return 0

    if args.commande == "relectures":
        with engine.connect() as connexion:
            lignes = connexion.execute(
                text(
                    "SELECT run_id, relu_par, MAX(relu_le) AS le, COUNT(*) AS relus,"
                    " SUM(bien_place) AS bien FROM relectures"
                    " GROUP BY run_id, relu_par ORDER BY le DESC LIMIT :limite"
                ),
                {"limite": args.limit},
            ).all()
        print("Relu le              Par          Bien placés  Run")
        for l in lignes:
            part = (l.bien or 0) / l.relus if l.relus else 0
            print(f"{str(l.le):<20} {l.relu_par:<12} {l.bien or 0:>3}/{l.relus:<3} {part:>4.0%}  {l.run_id}")
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
