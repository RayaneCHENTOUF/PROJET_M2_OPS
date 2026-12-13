from pathlib import Path

from mlops.embeddings import vectoriser_articles


def test_vectorisation_de_dix_articles_et_reutilisation_du_cache(tmp_path: Path):
    articles = [
        {"id": f"article-{i}", "titre": f"Titre {i}", "extrait": f"Extrait {i}"}
        for i in range(10)
    ]
    appels = []

    def encodeur(textes):
        appels.append(textes)
        return [[float(i), 1.0, 0.5] for i in range(len(textes))]

    premier = vectoriser_articles(articles, tmp_path, "modele-test", encodeur)
    second = vectoriser_articles(articles, tmp_path, "modele-test", encodeur)

    assert len(premier) == 10
    assert second == premier
    assert len(appels) == 1
    assert len(appels[0]) == 10
    assert len(list((tmp_path / "modele-test").glob("*.json"))) == 10


def test_article_modifie_est_revectorise(tmp_path: Path):
    article = {"id": "article-1", "titre": "Titre", "extrait": "Extrait"}
    appels = []

    def encodeur(textes):
        appels.append(textes)
        return [[float(len(appels)), 1.0]]

    vectoriser_articles([article], tmp_path, "modele-test", encodeur)
    vectoriser_articles(
        [{"id": "article-1", "titre": "Titre modifie", "extrait": "Extrait"}],
        tmp_path,
        "modele-test",
        encodeur,
    )

    assert len(appels) == 2
