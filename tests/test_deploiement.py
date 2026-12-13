"""Promotion par la CI (TD 6) : jeu de référence, évaluation hors ligne, déploiement."""

from datetime import datetime, timezone

import pytest
from sqlalchemy import text

from collect.config import RACINE
from mlops import registre
from mlops.evaluation import CANDIDAT, RECALE, charger_evaluation
from mlops.pipeline import charger_configuration

CONFIG = charger_configuration(RACINE / "config" / "clustering.yaml")
EVALUATION = charger_evaluation(RACINE / "config" / "evaluation.yaml")
MAINTENANT = datetime(2026, 12, 13, 7, 0, tzinfo=timezone.utc)


def _vecteur(groupe: int, rang: int) -> list[float]:
    """12 groupes bien séparés de 6 articles, plus des articles isolés (groupe -1)."""
    vecteur = [0.0] * 16
    if groupe == -1:
        vecteur[15] = 1.0
        vecteur[rang % 15] = 0.9
    else:
        vecteur[groupe] = 1.0
        vecteur[(groupe + 1) % 12] = 0.01 * rang
    return vecteur


def _articles(nombre_groupes=12, par_groupe=6, isoles=10):
    articles = []
    for groupe in range(nombre_groupes):
        for rang in range(par_groupe):
            articles.append({"id": f"g{groupe:02d}-{rang}", "source": f"Source {rang % 3}",
                             "titre": f"Sujet{groupe} evenement{groupe} titre {rang}",
                             "extrait": f"Sujet{groupe} extrait", "vecteur": _vecteur(groupe, rang)})
    for rang in range(isoles):
        articles.append({"id": f"iso-{rang}", "source": "Source isolee",
                         "titre": f"Divers {rang}", "extrait": "",
                         "vecteur": _vecteur(-1, rang)})
    return articles


# ---------------------------------------------------------- évaluation hors ligne

def test_une_bonne_configuration_passe_sur_le_jeu_de_reference():
    from mlops.reference import evaluer_configuration

    jeu = {"modele": CONFIG["embedding"]["model"], "articles": _articles()}

    resultats = {r.methode: r for r in evaluer_configuration(jeu, CONFIG, EVALUATION)}

    assert resultats["hdbscan"].evaluation.verdict == CANDIDAT
    assert resultats["hdbscan"].resultat.nombre_themes == 12


def test_une_mauvaise_configuration_est_recalee_sur_le_jeu_de_reference():
    from mlops.reference import evaluer_configuration

    mauvaise = {**CONFIG, "comparison": {**CONFIG["comparison"], "methods": ["hdbscan"],
                                         "hdbscan": {"min_cluster_size": 50}}}
    jeu = {"modele": CONFIG["embedding"]["model"], "articles": _articles()}

    (resultat,) = evaluer_configuration(jeu, mauvaise, EVALUATION)

    assert resultat.evaluation.verdict == RECALE


def test_le_jeu_de_reference_doit_venir_du_meme_modele():
    from mlops.reference import evaluer_configuration

    with pytest.raises(ValueError, match="régénérer"):
        evaluer_configuration({"modele": "autre-modele", "articles": _articles()},
                              CONFIG, EVALUATION)


def test_le_jeu_de_reference_versionne_est_lisible_et_coherent():
    from mlops.reference import charger, evaluer_configuration

    jeu = charger(RACINE / "tests" / "fixtures" / "reference.json.gz")

    assert len(jeu["articles"]) >= 100
    assert {"id", "source", "titre", "extrait", "vecteur"} <= set(jeu["articles"][0])
    # La configuration du dépôt doit passer sur le jeu versionné : c'est la
    # vérification que la CI fait à chaque PR.
    principal = next(r for r in evaluer_configuration(jeu, CONFIG, EVALUATION)
                     if r.methode == CONFIG["clustering"]["method"])
    assert principal.evaluation.verdict != RECALE


def test_export_puis_chargement(engine, tmp_path, monkeypatch):
    import mlops.reference as reference

    articles = _articles(nombre_groupes=2, par_groupe=3, isoles=0)
    with engine.begin() as c:
        for a in articles:
            c.execute(text(
                "INSERT INTO articles_propres (id, source, lien, titre, cle_titre, extrait,"
                " publie_le, recupere_le, chemin_brut, passage, traite_le) VALUES (:id, :s,"
                " :id, :t, :t, :e, '2026-12-13 06:00:00', '2026-12-13 06:00:00', 'x', 'p',"
                " '2026-12-13 06:00:00')"), {"id": a["id"], "s": a["source"], "t": a["titre"],
                                              "e": a["extrait"]})
    vecteurs = {a["id"]: a["vecteur"] for a in articles}
    monkeypatch.setattr(reference, "vectoriser_articles",
                        lambda arts, cache, modele: {str(x["id"]): vecteurs[x["id"]] for x in arts})
    sortie = tmp_path / "ref.json.gz"

    nombre = reference.exporter(engine, tmp_path, "m", MAINTENANT, 24, sortie)
    jeu = reference.charger(sortie)

    assert nombre == 6
    assert jeu["modele"] == "m" and len(jeu["articles"]) == 6
    assert jeu["articles"][0]["vecteur"] == vecteurs[jeu["articles"][0]["id"]]


# ----------------------------------------------------------------- déploiement

@pytest.fixture
def base_du_jour(engine, monkeypatch):
    """Articles du jour en base, vecteurs fournis sans modèle."""
    import mlops.pipeline as pipeline

    articles = _articles()
    with engine.begin() as c:
        for a in articles:
            c.execute(text(
                "INSERT INTO articles_propres (id, source, lien, titre, cle_titre, extrait,"
                " publie_le, recupere_le, chemin_brut, passage, traite_le) VALUES (:id, :s,"
                " :id, :t, :t, :e, '2026-12-13 06:00:00', '2026-12-13 06:00:00', 'x', 'p',"
                " '2026-12-13 06:00:00')"), {"id": a["id"], "s": a["source"], "t": a["titre"],
                                              "e": a["extrait"]})
    vecteurs = {a["id"]: a["vecteur"] for a in articles}
    monkeypatch.setattr(pipeline, "vectoriser_articles",
                        lambda arts, cache, modele: {str(x["id"]): vecteurs[x["id"]] for x in arts})
    return engine


def _ecrire(tmp_path, nom, configuration_texte):
    chemin = tmp_path / nom
    chemin.write_text(configuration_texte, encoding="utf-8")
    return chemin


def test_deployer_promeut_une_nouvelle_configuration(cfg, base_du_jour, tmp_path):
    from mlops.deploiement import deployer

    texte = (RACINE / "config" / "clustering.yaml").read_text(encoding="utf-8")
    actuelle = _ecrire(tmp_path, "actuelle.yaml", texte)
    nouvelle = _ecrire(tmp_path, "nouvelle.yaml",
                       texte.replace("min_cluster_size: 3", "min_cluster_size: 4"))

    assert deployer(cfg, base_du_jour, actuelle, MAINTENANT).action == "promue"   # v1
    resultat = deployer(cfg, base_du_jour, nouvelle, MAINTENANT)

    assert (resultat.action, resultat.version) == ("promue", "v2")
    assert registre.version_en_production(base_du_jour).version == "v2"
    dernier = registre.journal(base_du_jour)[0]
    assert (dernier.action, dernier.par) == ("promotion", "deploiement")


def test_deployer_ne_fait_rien_pour_une_configuration_connue(cfg, base_du_jour, tmp_path):
    from mlops.deploiement import deployer

    texte = (RACINE / "config" / "clustering.yaml").read_text(encoding="utf-8")
    v1 = _ecrire(tmp_path, "v1.yaml", texte)
    v2 = _ecrire(tmp_path, "v2.yaml", texte.replace("min_cluster_size: 3", "min_cluster_size: 4"))
    deployer(cfg, base_du_jour, v1, MAINTENANT)
    deployer(cfg, base_du_jour, v2, MAINTENANT)
    registre.retour_arriere(base_du_jour, "rayan", "v2 decevante")

    # Le dépôt contient toujours v2 : le déploiement ne doit pas annuler le retour arrière.
    resultat = deployer(cfg, base_du_jour, v2, MAINTENANT)

    assert resultat.action == "rien"
    assert registre.version_en_production(base_du_jour).version == "v1"


def test_deployer_refuse_une_configuration_recalee(cfg, base_du_jour, tmp_path):
    from mlops.deploiement import deployer

    texte = (RACINE / "config" / "clustering.yaml").read_text(encoding="utf-8")
    deployer(cfg, base_du_jour, _ecrire(tmp_path, "v1.yaml", texte), MAINTENANT)
    mauvaise = _ecrire(tmp_path, "mauvaise.yaml",
                       texte.replace("min_cluster_size: 3", "min_cluster_size: 50"))

    resultat = deployer(cfg, base_du_jour, mauvaise, MAINTENANT)

    assert resultat.action == "refusee"
    assert registre.version_en_production(base_du_jour).version == "v1"
    assert registre.trouver(base_du_jour, "v2").statut == registre.RECALE
