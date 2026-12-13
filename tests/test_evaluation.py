"""Évaluation des runs (TD 6) : seuils, verdict, dérive, run recalé, relecture."""

from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import text

from collect.config import RACINE
from mlops.evaluation import (
    CANDIDAT,
    RECALE,
    REVUE,
    Metriques,
    alertes_des_jours_precedents,
    charger_evaluation,
    evaluer,
)

CONFIG = charger_evaluation(RACINE / "config" / "evaluation.yaml")


def _metriques(**changements) -> Metriques:
    # Valeurs proches du run HDBSCAN du 13/12 : bon run, aucune alerte.
    valeurs = dict(nombre_articles=294, nombre_themes=19, part_bruit=0.585,
                   silhouette=0.244, taille_max=17)
    valeurs.update(changements)
    return Metriques(**valeurs)


def test_un_bon_run_est_candidat():
    evaluation = evaluer(_metriques(), CONFIG)

    assert evaluation.verdict == CANDIDAT
    assert evaluation.motifs == []
    assert evaluation.alertes == []


@pytest.mark.parametrize(
    "changement, motif",
    [
        ({"part_bruit": 0.85}, "bruit"),
        ({"taille_max": 139}, "plus gros thème"),       # groupe fourre-tout K-Means
        ({"silhouette": 0.06}, "silhouette"),            # K-Means k=8
        ({"nombre_themes": 2}, "thèmes"),
        ({"nombre_articles": 20, "taille_max": 1}, "articles"),
    ],
)
def test_un_seuil_de_refus_recale_le_run(changement, motif):
    evaluation = evaluer(_metriques(**changement), CONFIG)

    assert evaluation.verdict == RECALE
    assert any(m.startswith(motif) for m in evaluation.motifs)


def test_une_alerte_isolee_ne_suffit_pas_pour_la_revue():
    evaluation = evaluer(_metriques(part_bruit=0.75), CONFIG, [set()])

    assert evaluation.verdict == CANDIDAT
    assert evaluation.alertes == ["part_bruit_max"]


def test_la_meme_alerte_deux_jours_de_suite_met_le_run_en_revue():
    evaluation = evaluer(_metriques(part_bruit=0.75), CONFIG, [{"part_bruit_max"}])

    assert evaluation.verdict == REVUE
    assert evaluation.motifs == ["dérive : bruit 75.0% > 70.0% depuis 2 jours"]


def test_deux_alertes_differentes_ne_font_pas_une_derive():
    evaluation = evaluer(_metriques(part_bruit=0.75), CONFIG, [{"silhouette_min"}])

    assert evaluation.verdict == CANDIDAT


def test_le_refus_l_emporte_sur_la_derive():
    evaluation = evaluer(_metriques(part_bruit=0.9), CONFIG, [{"part_bruit_max"}])

    assert evaluation.verdict == RECALE


def _inserer_run(engine, run_id, methode, fenetre_fin, alertes):
    with engine.begin() as c:
        c.execute(
            text(
                "INSERT INTO runs (id, demarre_le, termine_le, fenetre_debut, fenetre_fin,"
                " nombre_articles, hash_entree, modele, version_modele, methode, parametres,"
                " nombre_themes, taille_mediane, part_bruit, silhouette, alertes)"
                " VALUES (:id, :f, :f, :f, :f, 100, 'h', 'm', '1', :methode, '{}',"
                " 5, 3, 0.5, 0.3, :alertes)"
            ),
            {"id": run_id, "f": fenetre_fin, "methode": methode, "alertes": alertes},
        )


def test_les_alertes_de_la_veille_sont_lues_en_base(engine):
    _inserer_run(engine, "veille-1", "hdbscan", "2026-12-12 08:00:00", "part_bruit_max")
    _inserer_run(engine, "veille-2", "hdbscan", "2026-12-12 20:00:00", "silhouette_min")
    _inserer_run(engine, "autre-methode", "kmeans", "2026-12-12 09:00:00", "taille")
    _inserer_run(engine, "avant-veille", "hdbscan", "2026-12-11 09:00:00", "ancienne")

    maintenant = datetime(2026, 12, 13, 7, 0, tzinfo=timezone.utc)
    alertes = alertes_des_jours_precedents(engine, "hdbscan", maintenant, jours=2)

    assert alertes == [{"part_bruit_max", "silhouette_min"}]


# --------------------------------------------------------------------- pipeline

def _articles(engine, nombre):
    with engine.begin() as c:
        for i in range(nombre):
            c.execute(
                text(
                    "INSERT INTO articles_propres (id, source, lien, titre, cle_titre, extrait,"
                    " publie_le, recupere_le, chemin_brut, passage, traite_le)"
                    " VALUES (:id, :source, :lien, :titre, :titre, '', :date, :date, 'x',"
                    " 'p', :date)"
                ),
                {"id": f"a{i:03d}", "source": f"Source {i % 3}", "lien": f"http://x/{i}",
                 "titre": f"Article {i}", "date": "2026-12-13 06:00:00"},
            )


def _encodeur_deux_groupes(textes):
    return [[1.0, 0.0] if i % 2 else [0.0, 1.0] for i, _ in enumerate(textes)]


def test_un_run_recale_garde_sa_trace_mais_n_ecrit_aucun_theme(cfg, engine, monkeypatch, tmp_path):
    import mlops.pipeline as pipeline

    _articles(engine, 60)
    monkeypatch.setattr(
        pipeline, "vectoriser_articles",
        lambda articles, cache, modele: {
            str(a["id"]): v for a, v in zip(articles, _encodeur_deux_groupes(articles))
        },
    )
    config = tmp_path / "clustering.yaml"
    config.write_text(
        (RACINE / "config" / "clustering.yaml").read_text(encoding="utf-8")
        .replace("    - hdbscan\n    - kmeans\n    - dbscan\n    - agglomerative",
                 "    - kmeans")
        .replace("n_clusters: 8", "n_clusters: 2"),
        encoding="utf-8",
    )

    resumes = pipeline.executer_clustering(
        cfg, engine, config,
        maintenant=datetime(2026, 12, 13, 7, 0, tzinfo=timezone.utc),
        evaluation_path=RACINE / "config" / "evaluation.yaml",
    )

    # 2 thèmes de 30 articles : moins de 5 thèmes et un thème à 50 % -> recalé.
    assert [r.verdict for r in resumes] == [RECALE]
    with engine.connect() as c:
        run = c.execute(text("SELECT verdict, motifs, taille_max FROM runs")).one()
        nb_themes = c.execute(text("SELECT COUNT(*) FROM themes")).scalar()
        nb_affectations = c.execute(text("SELECT COUNT(*) FROM articles_themes")).scalar()
    assert run.verdict == RECALE
    assert "thèmes 2 < 5" in run.motifs
    assert run.taille_max == 30
    assert nb_themes == 0 and nb_affectations == 0


# -------------------------------------------------------------------- relecture

def test_relecture_d_un_echantillon_enregistree(engine):
    from mlops.relecture import (
        dernier_run_relisible,
        enregistrer_relecture,
        relire,
        tirer_echantillon,
    )

    _articles(engine, 12)
    _inserer_run(engine, "run-1", "hdbscan", "2026-12-13 06:00:00", None)
    with engine.begin() as c:
        c.execute(text("INSERT INTO themes (id, run_id, numero, nom, taille)"
                       " VALUES ('run-1-theme-0', 'run-1', 0, 'Serbie · Usine', 12)"))
        for i in range(12):
            c.execute(text("INSERT INTO articles_themes (run_id, article_id, theme_id, label)"
                           " VALUES ('run-1', :a, 'run-1-theme-0', 0)"), {"a": f"a{i:03d}"})

    assert dernier_run_relisible(engine, "hdbscan") == "run-1"
    echantillon = tirer_echantillon(engine, "run-1", taille=10, graine=1)
    assert len(echantillon) == 10
    assert echantillon == tirer_echantillon(engine, "run-1", taille=10, graine=1)

    reponses = iter(["o", "x", "o", "n"] + ["o"] * 7)   # « x » est redemandé
    jugements = relire(echantillon, lambda _: next(reponses), afficher=lambda _: None)
    bilan = enregistrer_relecture(engine, "run-1", jugements, "test")

    assert (bilan.relus, bilan.bien_places) == (10, 9)
    with engine.connect() as c:
        assert c.execute(text("SELECT COUNT(*) FROM relectures")).scalar() == 10


def test_quitter_la_relecture_garde_les_jugements_deja_donnes():
    from mlops.relecture import ArticleARelire, relire

    echantillon = [ArticleARelire(str(i), "t", "Thème", "S", f"Titre {i}") for i in range(5)]
    reponses = iter(["o", "n", "q"])

    jugements = relire(echantillon, lambda _: next(reponses), afficher=lambda _: None)

    assert [bien for _, bien in jugements] == [True, False]
