"""Déploiement : la configuration de `main` passe en production après le merge.

Lancé par la tâche Airflow `deployer`, avant `regrouper`. Après un merge et un
`git pull`, le fichier config/clustering.yaml contient la configuration
validée par la CI. Si elle n'a jamais été vue par le registre, elle est
évaluée sur les articles du jour, puis promue si son run principal passe les
seuils.

Une configuration déjà connue du registre n'est jamais re-promue ici : après un
retour arrière manuel, le déploiement ne remet pas de force l'ancienne version.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional

from sqlalchemy.engine import Engine

from collect.config import Config
from . import registre
from .pipeline import CONFIG_CLUSTERING, charger_configuration, executer_clustering

PAR = "deploiement"


@dataclass(frozen=True)
class ResultatDeploiement:
    action: str          # rien, promue, refusee
    version: Optional[str]
    message: str


def deployer(
    cfg: Config,
    engine: Engine,
    configuration_path: Path = CONFIG_CLUSTERING,
    maintenant: Optional[datetime] = None,
) -> ResultatDeploiement:
    configuration = charger_configuration(configuration_path)

    if registre.version_en_production(engine) is None:
        version = registre.initialiser(engine, configuration, PAR)
        return ResultatDeploiement("promue", version.version,
                                   f"registre vide : {version.version} initialisée en production")

    connue = registre.trouver_par_configuration(engine, configuration)
    if connue is not None:
        return ResultatDeploiement(
            "rien", connue.version,
            f"configuration du dépôt déjà connue ({connue.version}, {connue.statut}) : rien à déployer",
        )

    executer_clustering(cfg, engine, configuration_path, maintenant=maintenant)
    evaluee = registre.trouver_par_configuration(engine, configuration)
    if evaluee is None or evaluee.statut != registre.CANDIDAT:
        return ResultatDeploiement(
            "refusee", evaluee.version if evaluee else None,
            "nouvelle configuration recalée sur les articles du jour : la production ne change pas",
        )
    registre.promouvoir(
        engine, evaluee.version, PAR,
        f"nouvelle configuration du dépôt (empreinte {evaluee.empreinte[:12]})",
    )
    return ResultatDeploiement("promue", evaluee.version,
                               f"{evaluee.version} évaluée puis promue en production")
