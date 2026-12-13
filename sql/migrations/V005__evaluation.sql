-- V005 : évaluation des runs et relecture d'un échantillon (TD 6).

-- Verdict de chaque run : candidat, revue ou recale (NULL pour les runs antérieurs).
ALTER TABLE runs ADD COLUMN taille_max INT NULL;
ALTER TABLE runs ADD COLUMN verdict VARCHAR(20) NULL;
ALTER TABLE runs ADD COLUMN motifs TEXT NULL;
-- Alertes de vigilance du run, séparées par des virgules (règle de dérive).
ALTER TABLE runs ADD COLUMN alertes VARCHAR(255) NULL;

-- Échantillon d'articles relus à la main : chaque article est-il bien placé ?
CREATE TABLE relectures (
    id              VARCHAR(64)  NOT NULL PRIMARY KEY,
    run_id          VARCHAR(64)  NOT NULL,
    article_id      VARCHAR(32)  NOT NULL,
    theme_id        VARCHAR(100) NOT NULL,
    bien_place      SMALLINT     NOT NULL,
    relu_le         DATETIME     NOT NULL,
    relu_par        VARCHAR(100) NOT NULL
);

CREATE INDEX idx_relectures_run ON relectures (run_id);
