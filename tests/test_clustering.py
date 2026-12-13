import pytest

from mlops.clustering import (
    nommer_themes,
    regrouper_agglomeratif,
    regrouper_dbscan,
    regrouper_kmeans,
)


def test_kmeans_regroupe_des_vecteurs_reproductiblement():
    vecteurs = [
        [1.0, 1.0],
        [1.1, 0.9],
        [0.9, 1.2],
        [10.0, 10.0],
        [10.2, 9.8],
        [9.8, 10.1],
    ]

    premier = regrouper_kmeans(vecteurs, n_clusters=2, random_state=42)
    second = regrouper_kmeans(vecteurs, n_clusters=2, random_state=42)

    assert premier.labels == second.labels
    assert premier.nombre_themes == 2
    assert premier.taille_mediane == 3.0
    assert premier.part_bruit == 0.0
    assert premier.silhouette > 0.9


def test_kmeans_refuse_un_nombre_de_groupes_invalide():
    with pytest.raises(ValueError):
        regrouper_kmeans([[1.0, 2.0]], n_clusters=2)


def test_dbscan_trouve_deux_groupes_et_le_bruit():
    vecteurs = [
        [1.0, 1.0],
        [1.1, 0.9],
        [10.0, 10.0],
        [10.1, 9.9],
        [50.0, 50.0],
    ]

    resultat = regrouper_dbscan(vecteurs, eps=0.3, min_samples=2)

    assert resultat.nombre_themes == 2
    assert resultat.part_bruit == pytest.approx(0.2)
    assert resultat.silhouette > 0.9


def test_agglomeratif_regroupe_les_memes_vecteurs():
    vecteurs = [
        [1.0, 1.0],
        [1.1, 0.9],
        [10.0, 10.0],
        [10.1, 9.9],
    ]

    resultat = regrouper_agglomeratif(vecteurs, n_clusters=2)

    assert resultat.nombre_themes == 2
    assert resultat.taille_mediane == 2.0
    assert resultat.part_bruit == 0.0


def test_nommage_par_termes_tfidf():
    articles = [
        {"titre": "Le football lyonnais gagne", "extrait": "Match football à Lyon"},
        {"titre": "Football : victoire lyonnaise", "extrait": "Lyon remporte le match"},
        {"titre": "La météo annonce la pluie", "extrait": "Pluie forte demain"},
        {"titre": "Météo : pluies attendues", "extrait": "Prévisions de pluie"},
    ]

    noms = nommer_themes(articles, [0, 0, 1, 1], top_terms=2)

    assert 0 in noms and 1 in noms
    assert "Football" in noms[0]
    assert "Pluie" in noms[1]


def test_normalisation_ramene_les_vecteurs_a_une_norme_unitaire():
    from mlops.pipeline import normaliser

    vecteurs = normaliser([[3.0, 4.0], [0.0, 2.0], [0.0, 0.0]])

    assert vecteurs[0] == pytest.approx([0.6, 0.8])
    assert vecteurs[1] == pytest.approx([0.0, 1.0])
    assert vecteurs[2] == [0.0, 0.0]


def _deux_groupes_et_un_isole():
    return [
        [1.0, 0.0], [0.99, 0.01], [0.98, 0.02], [0.97, 0.03],
        [0.0, 1.0], [0.01, 0.99], [0.02, 0.98], [0.03, 0.97],
        [-1.0, -1.0],
    ]


def test_hdbscan_trouve_deux_groupes_sans_seuil_de_distance():
    from mlops.clustering import regrouper_hdbscan

    resultat = regrouper_hdbscan(_deux_groupes_et_un_isole(), min_cluster_size=3)

    assert resultat.nombre_themes == 2
    assert resultat.labels[0] == resultat.labels[3]
    assert resultat.labels[4] == resultat.labels[7]
    assert resultat.labels[0] != resultat.labels[4]
    assert resultat.labels[8] == -1


def test_hdbscan_refuse_un_min_cluster_size_trop_petit():
    from mlops.clustering import regrouper_hdbscan

    with pytest.raises(ValueError):
        regrouper_hdbscan([[0.0, 1.0], [1.0, 0.0]], min_cluster_size=1)


def test_filtre_renvoie_au_bruit_un_theme_d_une_seule_source():
    from mlops.clustering import filtrer_par_sources, regrouper_hdbscan

    vecteurs = _deux_groupes_et_un_isole()
    resultat = regrouper_hdbscan(vecteurs, min_cluster_size=3)
    groupe_mono = resultat.labels[0]
    sources = [
        "Le Monde" if label == groupe_mono else f"Source {index}"
        for index, label in enumerate(resultat.labels)
    ]

    filtre = filtrer_par_sources(resultat, sources, vecteurs, min_sources=2)

    assert filtre.nombre_themes == 1
    assert all(filtre.labels[index] == -1 for index in range(4))
    assert filtre.labels[4] == 0
    assert filtre.part_bruit == pytest.approx(5 / 9)


def test_nommage_ignore_mots_courants_et_termes_d_un_seul_article():
    articles = [
        {"titre": "Explosion d'une usine en Serbie jeudi", "extrait": "Ils ont été évacués"},
        {"titre": "Serbie : le bilan de l'explosion de l'usine", "extrait": "Bilan lourd"},
        {"titre": "Explosion en Serbie, deuil national", "extrait": "Une usine détruite"},
    ]

    nom = nommer_themes(articles, [0, 0, 0], top_terms=3)[0]

    assert "Serbie" in nom and "Explosion" in nom
    for mot in ("Jeudi", "Ont", "Ete", "Deuil"):
        assert mot not in nom.split(" · ")
