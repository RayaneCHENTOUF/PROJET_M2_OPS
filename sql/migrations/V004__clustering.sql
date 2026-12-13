-- V004 : résultats et traçabilité du regroupement thématique (TD 5).

CREATE TABLE runs (
    id              VARCHAR(64)  NOT NULL PRIMARY KEY,
    demarre_le      DATETIME     NOT NULL,
    termine_le      DATETIME     NOT NULL,
    fenetre_debut   DATETIME     NOT NULL,
    fenetre_fin     DATETIME     NOT NULL,
    nombre_articles INT          NOT NULL,
    hash_entree     VARCHAR(64)  NOT NULL,
    modele          VARCHAR(255) NOT NULL,
    version_modele  VARCHAR(50)  NOT NULL,
    methode         VARCHAR(50)  NOT NULL,
    parametres      TEXT         NOT NULL,
    nombre_themes   INT          NOT NULL,
    taille_mediane  DOUBLE       NOT NULL,
    part_bruit      DOUBLE       NOT NULL,
    silhouette      DOUBLE       NOT NULL
);

CREATE TABLE themes (
    id              VARCHAR(100) NOT NULL PRIMARY KEY,
    run_id          VARCHAR(64)  NOT NULL,
    numero          INT          NOT NULL,
    nom             VARCHAR(255) NOT NULL,
    taille          INT          NOT NULL
);

CREATE INDEX idx_themes_run ON themes (run_id);

CREATE TABLE articles_themes (
    run_id          VARCHAR(64) NOT NULL,
    article_id      VARCHAR(32) NOT NULL,
    theme_id        VARCHAR(100) NULL,
    label            INT         NOT NULL,
    PRIMARY KEY (run_id, article_id)
);

CREATE INDEX idx_articles_themes_theme ON articles_themes (theme_id);
