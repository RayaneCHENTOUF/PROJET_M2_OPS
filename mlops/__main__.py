"""Commandes du pipeline MLOps.

    python -m mlops cluster       regroupe, évalue et enregistre les runs
    python -m mlops runs          derniers runs avec leur verdict
    python -m mlops relire        relit un échantillon d'articles du dernier run
    python -m mlops relectures    bilan des relectures enregistrées
    python -m mlops en-service    version en production (« quelle version tourne ce matin ? »)
    python -m mlops versions      registre des versions et journal des changements
    python -m mlops promouvoir    met une version candidate en production
    python -m mlops retour-arriere  remet en production la version précédente
    python -m mlops exporter-reference  exporte une journée d'articles + vecteurs pour la CI
    python -m mlops evaluer-reference   évalue une configuration sur ce jeu (CI, sans base)
    python -m mlops deployer      promeut la configuration du dépôt si elle est nouvelle
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from collect import db
from collect.config import RACINE, Config
from sqlalchemy import text

from . import registre
from .evaluation import RECALE, charger_evaluation
from .pipeline import CONFIG_CLUSTERING, CONFIG_EVALUATION, charger_configuration, executer_clustering
from .relecture import (
    dernier_run_relisible,
    enregistrer_relecture,
    relire,
    tirer_echantillon,
)

REFERENCE = RACINE / "tests" / "fixtures" / "reference.json.gz"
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
    cluster.add_argument(
        "--config", type=Path, default=None,
        help="évaluer ce fichier au lieu de la version en production (CI)",
    )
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

    subparsers.add_parser("en-service", help="version en production")
    versions = subparsers.add_parser("versions", help="registre et journal")
    versions.add_argument("--limit", type=int, default=10)
    promotion = subparsers.add_parser("promouvoir", help="met une version en production")
    promotion.add_argument("version", help="ex. v2")
    promotion.add_argument("--par", default=None)
    promotion.add_argument("--motif", default=None)
    retour = subparsers.add_parser("retour-arriere", help="revient à la version précédente")
    retour.add_argument("--par", default=None)
    retour.add_argument("--motif", default=None)

    export = subparsers.add_parser("exporter-reference", help="jeu de référence pour la CI")
    export.add_argument("--sortie", type=Path, default=REFERENCE)
    export.add_argument("--fin", help="fin de la fenêtre, AAAA-MM-JJ HH:MM (défaut : maintenant)")
    export.add_argument("--heures", type=int, default=24)

    hors_ligne = subparsers.add_parser("evaluer-reference",
                                       help="évalue une configuration sur le jeu de référence")
    hors_ligne.add_argument("--config", type=Path, default=CONFIG_CLUSTERING)
    hors_ligne.add_argument("--evaluation", type=Path, default=CONFIG_EVALUATION)
    hors_ligne.add_argument("--donnees", type=Path, default=REFERENCE)

    subparsers.add_parser("deployer", help="promeut la configuration du dépôt si nouvelle")

    args = parser.parse_args(argv)
    # Console Windows (cp1252) : ne pas planter sur un caractère non affichable.
    for flux in (sys.stdout, sys.stderr):
        if hasattr(flux, "reconfigure"):
            flux.reconfigure(errors="replace")

    # Seule commande sans base de données : elle tourne dans la CI.
    if args.commande == "evaluer-reference":
        return _evaluer_reference(args)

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
        print(f"Version : {resumes[0].version}"
              + (f" (évaluation de {args.config})" if args.config else " (en production)"))
        print(ENTETE)
        for r in resumes:
            print(_ligne(r.methode, r.nombre_articles, r.nombre_themes, r.taille_mediane,
                         r.part_bruit, r.silhouette, r.verdict, r.run_id))
            for motif in r.motifs:
                print(f"{'':>15}↳ {motif}")
        # Un run recalé n'est pas une panne : il est tracé, ses thèmes ne sont
        # pas écrits, et la tâche Airflow continue (le rapport qualité doit
        # partir quand même). Seul le run principal est signalé.
        principale = _methode_principale(engine, args.config)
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
        methode = _methode_principale(engine, None)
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

    if args.commande == "en-service":
        version = registre.version_en_production(engine)
        if version is None:
            print("Aucune version en production (elle sera créée au premier « cluster »).")
            return 1
        clustering = version.configuration["clustering"]
        print(f"{version.version} en production depuis le {version.promue_le}, "
              f"promue par {version.promue_par}")
        print(f"  méthode {clustering.get('method')}, modèle "
              f"{version.configuration['embedding']['model']}, empreinte {version.empreinte[:12]}")
        return 0

    if args.commande == "versions":
        print("Version  Statut      Empreinte     Créée le             Promue le            Par")
        for v in registre.lister(engine):
            print(f"{v.version:<8} {v.statut:<11} {v.empreinte[:12]:<13} {v.creee_le:<20} "
                  f"{v.promue_le or '-':<20} {v.promue_par or '-'}")
        print("\nJournal (plus récent d'abord)")
        for e in registre.journal(engine, args.limit):
            depuis = f" (remplace {e.version_precedente})" if e.version_precedente else ""
            motif = f" : {e.motif}" if e.motif else ""
            print(f"  {e.le}  {e.action:<15} {e.version}{depuis}  par {e.par}{motif}")
        return 0

    if args.commande in ("promouvoir", "retour-arriere"):
        par = args.par or getpass.getuser()
        try:
            if args.commande == "promouvoir":
                version = registre.promouvoir(engine, args.version, par, args.motif)
                print(f"{version.version} est maintenant en production.")
            else:
                quittee, remise = registre.retour_arriere(engine, par, args.motif)
                print(f"Retour arrière : {quittee} retirée, {remise} remise en production.")
        except registre.ErreurRegistre as erreur:
            print(f"Refusé : {erreur}", file=sys.stderr)
            return 1
        print("Le prochain « python -m mlops cluster » utilisera cette version.")
        return 0
    if args.commande == "exporter-reference":
        configuration = _configuration_en_service(engine)
        fin = (datetime.strptime(args.fin, "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)
               if args.fin else datetime.now(timezone.utc).replace(microsecond=0))
        from .reference import exporter

        nombre = exporter(engine, cfg.dossier_bruts.parent / "cache" / "embeddings",
                          str(configuration["embedding"]["model"]), fin, args.heures, args.sortie)
        print(f"{nombre} articles ({args.heures} h avant {fin:%Y-%m-%d %H:%M} UTC) "
              f"exportés dans {args.sortie}")
        return 0

    if args.commande == "deployer":
        from .deploiement import deployer

        resultat = deployer(cfg, engine)
        print(f"Déploiement : {resultat.message}")
        return 0
    return 1


def _configuration_en_service(engine) -> dict:
    version = registre.version_en_production(engine)
    return version.configuration if version else charger_configuration(CONFIG_CLUSTERING)


def _evaluer_reference(args) -> int:
    """Code retour 1 si le run de la méthode principale est recalé : la CI échoue."""
    from .reference import charger, evaluer_configuration

    configuration = charger_configuration(args.config)
    jeu = charger(args.donnees)
    resultats = evaluer_configuration(jeu, configuration, charger_evaluation(args.evaluation))
    principale = str(configuration["clustering"]["method"])

    lignes = [
        f"Configuration {args.config} évaluée sur {len(jeu['articles'])} articles "
        f"({jeu['fenetre_heures']} h avant {jeu['fenetre_fin']} UTC)",
        "",
        "| Méthode | Thèmes | Médiane | Bruit | Silhouette | Verdict | Motifs |",
        "|---|---:|---:|---:|---:|---|---|",
    ]
    for r in resultats:
        nom = f"**{r.methode}** (principale)" if r.methode == principale else r.methode
        lignes.append(
            f"| {nom} | {r.resultat.nombre_themes} | {r.resultat.taille_mediane:.1f} | "
            f"{r.resultat.part_bruit:.1%} | {r.resultat.silhouette:.3f} | "
            f"{r.evaluation.verdict} | {' ; '.join(r.evaluation.motifs) or '-'} |"
        )
    principal = next((r for r in resultats if r.methode == principale), None)
    if principal is None:
        conclusion = f"ÉCHEC : la méthode principale « {principale} » n'est pas dans comparison.methods"
        code = 1
    elif principal.evaluation.verdict == RECALE:
        conclusion = f"ÉCHEC : run principal ({principale}) recalé : cette configuration ne peut pas être promue"
        code = 1
    else:
        conclusion = f"OK : run principal ({principale}) {principal.evaluation.verdict} : promouvable"
        code = 0
    lignes += ["", conclusion]
    texte = "\n".join(lignes)
    print(texte)
    # Résumé affiché sur la page de la CI GitHub Actions.
    resume = os.getenv("GITHUB_STEP_SUMMARY")
    if resume:
        with open(resume, "a", encoding="utf-8") as fichier:
            fichier.write("## Évaluation de la configuration\n\n" + texte + "\n")
    return code


def _methode_principale(engine, config: Path | None) -> str:
    if config is not None:
        return str(charger_configuration(config)["clustering"]["method"])
    version = registre.version_en_production(engine)
    configuration = version.configuration if version else charger_configuration(CONFIG_CLUSTERING)
    return str(configuration["clustering"]["method"])


if __name__ == "__main__":
    raise SystemExit(main())
