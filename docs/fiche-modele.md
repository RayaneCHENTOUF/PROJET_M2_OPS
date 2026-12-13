# Fiche modèle : regroupement thématique de La Gazette

Le détail technique se trouve dans [mlops.md](mlops.md).

## Identité

| | |
|---|---|
| Nom | Regroupement thématique quotidien |
| Rôle | Regrouper les articles des dernières 24 h en thèmes nommés, pour la gazette |
| Version en service | celle que le registre marque `production` : `python -m mlops en-service` |
| Versions au 13/12/2026 | `v3` (HDBSCAN, `min_cluster_size: 3`, au moins 3 sources par thème) en production, déployée par la CI (PR #1) ; `v1` (au moins 2 sources) et `v2` (`min_cluster_size: 4`, démonstration) retirées |
| Code | `mlops/` ; réglages dans `config/clustering.yaml` et `config/evaluation.yaml` |
| Exécution | tâches Airflow `deployer` puis `regrouper` du DAG `collecte`, toutes les 30 min, sur CPU |

## Usage prévu

- **Prévu :** proposer chaque jour les sujets d'actualité repris par plusieurs
  médias (au moins 3 articles et 3 sources), avec un nom indicatif, comme base
  de la gazette.
- **Non prévu :** classer chaque article (58 % restent volontairement sans
  thème) ; juger la véracité ou l'importance d'un sujet ; publier les noms de
  thèmes sans relecture (ce sont des mots-clés, pas des titres rédigés).

## Données

- **Entrée :** table `articles_propres` (sortie du traitement qualité du TD4),
  fenêtre glissante de 24 h.
- **Champs utilisés :** `titre` et `extrait` uniquement. Ni texte intégral, ni
  image, ni donnée personnelle.
- **Couverture :** une dizaine de sources de presse française (nationale et
  régionale). La Dépêche du Midi pèse plus que les autres en volume.

## Méthode

1. **Embedding :** `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`
   (384 dimensions, multilingue, sans clé API), vecteurs normalisés, cache par
   article.
2. **Regroupement :** HDBSCAN, `min_cluster_size: 3` ; les articles isolés sont
   laissés hors thème.
3. **Filtre :** un thème doit être repris par au moins 3 sources (v3 ; 2 en v1).
4. **Nommage :** les 3 termes TF-IDF les plus caractéristiques, présents dans au
   moins 2 articles du thème.

K-Means, DBSCAN et Agglomerative tournent en parallèle pour comparaison.
K-Means et Agglomerative sont recalés chaque jour : ils forment un thème
fourre-tout et leur silhouette est trop faible.

## Évaluation

Faute de vérité terrain, l'évaluation combine trois mesures :

| Mesure | Règle | Résultat observé (HDBSCAN, 13/12) |
|---|---|---|
| Métriques internes | refus si < 5 thèmes, > 80 % de bruit, un thème > 10 % des articles, silhouette < 0,15 | 20 à 23 thèmes, 58 à 60 % de bruit, plus gros thème 6 %, silhouette 0,26 à 0,27 : **candidat** |
| Dérive | revue si la même alerte de vigilance revient 2 jours de suite | aucune dérive (un seul jour de données) |
| Relecture humaine | 10 articles tirés au hasard ; seuil de 70 % bien placés | **10/10** (13/12, run `…-hdbscan-69aa7db7`) |

Une lecture complète de 133 articles (22 thèmes) donne environ **86 %**
d'articles bien placés. Les grands événements sont regroupés sans erreur
(Miss France, explosion en Serbie, Écologistes et Mélenchon).

## Limites connues

1. **Champ lexical plutôt qu'événement :** des articles qui partagent une
   ambiance (« Noël », « feu », « mort ») sont regroupés sans raconter le même
   fait. Exemple : un thème « sport » qui mêle rugby, ski et biathlon.
2. **Petits thèmes fragiles :** dans un thème de 3 articles, un intrus en
   représente le tiers.
3. **Noms parfois peu parlants :** `Millions Euros · Millions · Euros` pour un
   thème sur Duralex. Un thème sans terme commun s'appelle `Thème N` et signale
   presque toujours un faux thème.
4. **Biais de volume :** une source très productive (La Dépêche du Midi) pèse
   plus dans les regroupements.
5. **Recul limité :** seuils et conclusions établis sur deux journées (12/11
   et 13/12/2026).

## Cycle de vie

| Étape | Mécanisme |
|---|---|
| Proposer un changement | PR qui modifie `config/clustering.yaml` |
| Évaluer | CI GitHub Actions : tests, puis `python -m mlops evaluer-reference` sur le jeu de référence (336 articles, 24 h avant le 13/12/2026 14:00 UTC) ; la CI échoue si le run principal est recalé |
| Déployer | merge, `git pull`, puis la tâche Airflow `deployer` évalue la configuration sur les articles du jour et la promeut si elle passe |
| Suivre | verdict de chaque run (`runs.verdict`), règle de dérive, relectures |
| Revenir en arrière | `python -m mlops retour-arriere` (démontré le 13/12/2026, tracé dans `registre_evenements`) |
| Démonstration complète | PR #1 (`min_sources` 2 → 3) : CI verte (18 thèmes, silhouette 0,29 sur le jeu de référence), merge, puis `deployer` promeut **v3** le 13/12/2026 à 14:56 UTC |

Hors du périmètre (choix du TD6) : pas de recherche automatique
d'hyperparamètres, pas de second modèle en A/B.

## Pistes

- Supprimer automatiquement les thèmes sans terme commun (`Thème N`).
- Nommer les thèmes à partir des titres, en gardant les noms propres
  (« Duralex », « Serbie »).
- Donner plus de poids au titre qu'à l'extrait.
- Évaluer un modèle d'embedding plus précis (`multilingual-e5-base`), si le
  coût CPU reste acceptable.
- Régénérer régulièrement le jeu de référence de la CI
  (`python -m mlops exporter-reference`), pour suivre l'évolution de la presse.
