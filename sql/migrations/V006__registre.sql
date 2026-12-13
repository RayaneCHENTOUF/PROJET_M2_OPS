-- V006 : registre des versions du modèle (TD 6).
--
-- Une version = un jeu de réglages du regroupement (config/clustering.yaml),
-- identifié par l'empreinte SHA-256 de son contenu. Une seule version a le
-- statut « production » : c'est celle que le pipeline lit au démarrage.

CREATE TABLE versions_modele (
    version         VARCHAR(20)  NOT NULL PRIMARY KEY,   -- v1, v2...
    empreinte       VARCHAR(64)  NOT NULL UNIQUE,
    configuration   TEXT         NOT NULL,               -- clustering.yaml en JSON
    statut          VARCHAR(20)  NOT NULL,               -- candidat, recale, production, retiree
    creee_le        DATETIME     NOT NULL,
    run_id          VARCHAR(64)  NULL,                   -- run d'évaluation de la version
    promue_le       DATETIME     NULL,
    promue_par      VARCHAR(100) NULL
);

-- Journal : chaque changement de version en service est une action tracée.
CREATE TABLE registre_evenements (
    id                  VARCHAR(64)  NOT NULL PRIMARY KEY,
    le                  DATETIME     NOT NULL,
    action              VARCHAR(20)  NOT NULL,           -- initialisation, promotion, retour_arriere
    version             VARCHAR(20)  NOT NULL,           -- version mise en production
    version_precedente  VARCHAR(20)  NULL,               -- version qu'elle remplace
    par                 VARCHAR(100) NOT NULL,
    motif               VARCHAR(500) NULL
);

-- Version qui a produit chaque run.
ALTER TABLE runs ADD COLUMN version VARCHAR(20) NULL;
