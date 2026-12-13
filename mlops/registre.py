"""Registre des versions du modèle : quelle version tourne, promotion, retour arrière.

Une version est un jeu de réglages du regroupement (le contenu de
config/clustering.yaml). Statuts :

    candidat    évaluée, son run principal a passé les seuils
    recale      évaluée, son run principal a été recalé : non promouvable
    production  la version en service, lue par le pipeline au démarrage (une seule)
    retiree     a été en production, remplacée depuis
"""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

CANDIDAT = "candidat"
RECALE = "recale"
PRODUCTION = "production"
RETIREE = "retiree"


class ErreurRegistre(Exception):
    """Action impossible sur le registre (version inconnue, pas de version précédente...)."""


@dataclass(frozen=True)
class Version:
    version: str
    empreinte: str
    configuration: dict
    statut: str
    creee_le: str
    run_id: Optional[str]
    promue_le: Optional[str]
    promue_par: Optional[str]


def empreinte_configuration(configuration: dict) -> str:
    contenu = json.dumps(configuration, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(contenu.encode("utf-8")).hexdigest()


def _maintenant() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _version(ligne) -> Version:
    return Version(
        version=ligne.version,
        empreinte=ligne.empreinte,
        configuration=json.loads(ligne.configuration),
        statut=ligne.statut,
        creee_le=str(ligne.creee_le),
        run_id=ligne.run_id,
        promue_le=str(ligne.promue_le) if ligne.promue_le else None,
        promue_par=ligne.promue_par,
    )


_COLONNES = "version, empreinte, configuration, statut, creee_le, run_id, promue_le, promue_par"


def _une(connexion: Connection, condition: str, parametres: dict) -> Optional[Version]:
    ligne = connexion.execute(
        text(f"SELECT {_COLONNES} FROM versions_modele WHERE {condition}"), parametres
    ).first()
    return _version(ligne) if ligne else None


def version_en_production(engine: Engine) -> Optional[Version]:
    with engine.connect() as connexion:
        return _une(connexion, "statut = :s", {"s": PRODUCTION})


def trouver(engine: Engine, version: str) -> Optional[Version]:
    with engine.connect() as connexion:
        return _une(connexion, "version = :v", {"v": version})


def trouver_par_configuration(engine: Engine, configuration: dict) -> Optional[Version]:
    with engine.connect() as connexion:
        return _une(connexion, "empreinte = :e", {"e": empreinte_configuration(configuration)})


def lister(engine: Engine) -> list[Version]:
    with engine.connect() as connexion:
        lignes = connexion.execute(
            text(f"SELECT {_COLONNES} FROM versions_modele ORDER BY creee_le, version")
        ).all()
    return sorted((_version(l) for l in lignes), key=lambda v: int(v.version[1:]))


def journal(engine: Engine, limite: int = 20) -> list:
    with engine.connect() as connexion:
        return connexion.execute(
            text(
                "SELECT le, action, version, version_precedente, par, motif"
                " FROM registre_evenements ORDER BY le DESC, id DESC LIMIT :limite"
            ),
            {"limite": limite},
        ).all()


def _prochaine_version(connexion: Connection) -> str:
    versions = connexion.execute(text("SELECT version FROM versions_modele")).scalars()
    numeros = [int(v[1:]) for v in versions if v.startswith("v") and v[1:].isdigit()]
    return f"v{max(numeros, default=0) + 1}"


def _tracer(connexion: Connection, action: str, version: str,
            precedente: Optional[str], par: str, motif: Optional[str]) -> None:
    connexion.execute(
        text(
            "INSERT INTO registre_evenements (id, le, action, version, version_precedente,"
            " par, motif) VALUES (:id, :le, :action, :version, :precedente, :par, :motif)"
        ),
        # Identifiant croissant : départage les événements d'une même seconde.
        {"id": f"{time.time_ns():020d}-{uuid.uuid4().hex[:8]}", "le": _maintenant(),
         "action": action, "version": version,
         "precedente": precedente, "par": par, "motif": motif},
    )


def initialiser(engine: Engine, configuration: dict, par: str) -> Version:
    """Premier démarrage : la configuration du dépôt devient v1, en production."""
    with engine.begin() as connexion:
        existante = _une(connexion, "statut = :s", {"s": PRODUCTION})
        if existante:
            return existante
        connue = _une(connexion, "empreinte = :e", {"e": empreinte_configuration(configuration)})
        maintenant = _maintenant()
        if connue:
            version = connue.version
            connexion.execute(
                text("UPDATE versions_modele SET statut = :s, promue_le = :le, promue_par = :par"
                     " WHERE version = :v"),
                {"s": PRODUCTION, "le": maintenant, "par": par, "v": version},
            )
        else:
            version = _prochaine_version(connexion)
            connexion.execute(
                text(
                    "INSERT INTO versions_modele (version, empreinte, configuration, statut,"
                    " creee_le, promue_le, promue_par)"
                    " VALUES (:v, :e, :c, :s, :le, :le, :par)"
                ),
                {"v": version, "e": empreinte_configuration(configuration),
                 "c": json.dumps(configuration, ensure_ascii=False, sort_keys=True),
                 "s": PRODUCTION, "le": maintenant, "par": par},
            )
        _tracer(connexion, "initialisation", version, None, par,
                "aucune version en production : configuration du dépôt")
        return _une(connexion, "version = :v", {"v": version})


def enregistrer_evaluation(engine: Engine, configuration: dict, run_id: Optional[str],
                           passe: bool) -> Version:
    """Enregistre le résultat de l'évaluation d'une configuration hors production.

    Une configuration inconnue devient une nouvelle version. La version en
    production n'est jamais modifiée par une évaluation.
    """
    statut = CANDIDAT if passe else RECALE
    with engine.begin() as connexion:
        connue = _une(connexion, "empreinte = :e", {"e": empreinte_configuration(configuration)})
        if connue is None:
            version = _prochaine_version(connexion)
            connexion.execute(
                text(
                    "INSERT INTO versions_modele (version, empreinte, configuration, statut,"
                    " creee_le, run_id) VALUES (:v, :e, :c, :s, :le, :run)"
                ),
                {"v": version, "e": empreinte_configuration(configuration),
                 "c": json.dumps(configuration, ensure_ascii=False, sort_keys=True),
                 "s": statut, "le": _maintenant(), "run": run_id},
            )
        else:
            version = connue.version
            if connue.statut != PRODUCTION:
                connexion.execute(
                    text("UPDATE versions_modele SET statut = :s, run_id = :run WHERE version = :v"),
                    {"s": statut, "run": run_id, "v": version},
                )
        return _une(connexion, "version = :v", {"v": version})


def _mettre_en_production(connexion: Connection, cible: str, par: str) -> None:
    connexion.execute(
        text("UPDATE versions_modele SET statut = :retiree WHERE statut = :production"),
        {"retiree": RETIREE, "production": PRODUCTION},
    )
    connexion.execute(
        text("UPDATE versions_modele SET statut = :s, promue_le = :le, promue_par = :par"
             " WHERE version = :v"),
        {"s": PRODUCTION, "le": _maintenant(), "par": par, "v": cible},
    )


def promouvoir(engine: Engine, version: str, par: str, motif: Optional[str] = None) -> Version:
    """Met une version évaluée en production. La précédente passe en « retiree »."""
    with engine.begin() as connexion:
        cible = _une(connexion, "version = :v", {"v": version})
        if cible is None:
            raise ErreurRegistre(f"version inconnue : {version}")
        if cible.statut == PRODUCTION:
            raise ErreurRegistre(f"{version} est déjà en production")
        if cible.statut == RECALE:
            raise ErreurRegistre(f"{version} a été recalée à l'évaluation : promotion refusée")
        if cible.statut == CANDIDAT and not cible.run_id:
            raise ErreurRegistre(f"{version} n'a pas de run d'évaluation")
        actuelle = _une(connexion, "statut = :s", {"s": PRODUCTION})
        _mettre_en_production(connexion, version, par)
        _tracer(connexion, "promotion", version, actuelle.version if actuelle else None,
                par, motif)
        return _une(connexion, "version = :v", {"v": version})


def retour_arriere(engine: Engine, par: str, motif: Optional[str] = None) -> tuple[str, str]:
    """Remet en production la version que l'actuelle a remplacée.

    Exécuté deux fois de suite, revient à la version de départ.
    Renvoie (version quittée, version remise en service).
    """
    with engine.begin() as connexion:
        actuelle = _une(connexion, "statut = :s", {"s": PRODUCTION})
        if actuelle is None:
            raise ErreurRegistre("aucune version en production")
        evenement = connexion.execute(
            text(
                "SELECT version_precedente FROM registre_evenements WHERE version = :v"
                " ORDER BY le DESC, id DESC LIMIT 1"
            ),
            {"v": actuelle.version},
        ).first()
        precedente = evenement.version_precedente if evenement else None
        if not precedente:
            raise ErreurRegistre(
                f"{actuelle.version} n'a pas de version précédente : retour arrière impossible"
            )
        _mettre_en_production(connexion, precedente, par)
        _tracer(connexion, "retour_arriere", precedente, actuelle.version, par, motif)
        return actuelle.version, precedente
