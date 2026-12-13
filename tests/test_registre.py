"""Registre des versions (TD 6) : version en service, promotion, retour arrière."""

import pytest
from sqlalchemy import text

from mlops import registre

CONFIG_V1 = {"clustering": {"method": "hdbscan"}, "comparison": {"hdbscan": {"min_cluster_size": 3}}}
CONFIG_V2 = {"clustering": {"method": "hdbscan"}, "comparison": {"hdbscan": {"min_cluster_size": 4}}}
CONFIG_V3 = {"clustering": {"method": "hdbscan"}, "comparison": {"hdbscan": {"min_cluster_size": 9}}}


def test_premier_demarrage_la_configuration_devient_v1_en_production(engine):
    assert registre.version_en_production(engine) is None

    v1 = registre.initialiser(engine, CONFIG_V1, "pipeline")

    assert (v1.version, v1.statut) == ("v1", registre.PRODUCTION)
    assert registre.version_en_production(engine).configuration == CONFIG_V1
    # Un second appel ne crée rien de plus.
    assert registre.initialiser(engine, CONFIG_V2, "pipeline").version == "v1"
    assert len(registre.lister(engine)) == 1


def test_une_evaluation_ne_touche_pas_a_la_production(engine):
    registre.initialiser(engine, CONFIG_V1, "pipeline")

    v2 = registre.enregistrer_evaluation(engine, CONFIG_V2, "run-v2", passe=True)
    v3 = registre.enregistrer_evaluation(engine, CONFIG_V3, "run-v3", passe=False)
    meme = registre.enregistrer_evaluation(engine, CONFIG_V1, "run-v1-bis", passe=False)

    assert (v2.version, v2.statut) == ("v2", registre.CANDIDAT)
    assert (v3.version, v3.statut) == ("v3", registre.RECALE)
    assert (meme.version, meme.statut) == ("v1", registre.PRODUCTION)
    assert registre.version_en_production(engine).version == "v1"


def test_promotion_puis_retour_arriere_puis_retour_a_l_actuelle(engine):
    registre.initialiser(engine, CONFIG_V1, "pipeline")
    registre.enregistrer_evaluation(engine, CONFIG_V2, "run-v2", passe=True)

    registre.promouvoir(engine, "v2", "ci", "PR #12")
    assert registre.version_en_production(engine).version == "v2"
    assert registre.trouver(engine, "v1").statut == registre.RETIREE

    assert registre.retour_arriere(engine, "rayan", "test") == ("v2", "v1")
    assert registre.version_en_production(engine).version == "v1"

    assert registre.retour_arriere(engine, "rayan", "retour") == ("v1", "v2")
    assert registre.version_en_production(engine).version == "v2"

    actions = [(e.action, e.version, e.version_precedente) for e in registre.journal(engine)]
    assert actions == [
        ("retour_arriere", "v2", "v1"),
        ("retour_arriere", "v1", "v2"),
        ("promotion", "v2", "v1"),
        ("initialisation", "v1", None),
    ]


def test_une_seule_version_en_production(engine):
    registre.initialiser(engine, CONFIG_V1, "pipeline")
    registre.enregistrer_evaluation(engine, CONFIG_V2, "run-v2", passe=True)
    registre.promouvoir(engine, "v2", "ci")
    registre.retour_arriere(engine, "rayan")

    with engine.connect() as c:
        assert c.execute(text(
            "SELECT COUNT(*) FROM versions_modele WHERE statut = 'production'")).scalar() == 1


@pytest.mark.parametrize("version, message", [
    ("v9", "inconnue"),
    ("v1", "déjà en production"),
    ("v3", "recalée"),
])
def test_promotions_refusees(engine, version, message):
    registre.initialiser(engine, CONFIG_V1, "pipeline")
    registre.enregistrer_evaluation(engine, CONFIG_V2, "run-v2", passe=True)
    registre.enregistrer_evaluation(engine, CONFIG_V3, "run-v3", passe=False)

    with pytest.raises(registre.ErreurRegistre, match=message):
        registre.promouvoir(engine, version, "ci")


def test_retour_arriere_impossible_sans_version_precedente(engine):
    registre.initialiser(engine, CONFIG_V1, "pipeline")

    with pytest.raises(registre.ErreurRegistre, match="pas de version précédente"):
        registre.retour_arriere(engine, "rayan")
