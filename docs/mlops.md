# MLOps : regroupement des articles en thèmes

Ce document décrit l'étape qui regroupe chaque jour les articles propres en
thèmes nommés : modèle, paramètres, méthodes comparées, métriques, emplacement
des résultats, analyse de deux journées et limites.

## 1. Vue d'ensemble

```text
articles_propres (dernières 24 h)
        ↓  titre + extrait
embeddings (cache par article)
        ↓  normalisation L2
HDBSCAN  (+ K-Means, DBSCAN, Agglomerative en comparaison)
        ↓  filtre : au moins 2 sources par thème
nommage TF-IDF
        ↓
runs · themes · articles_themes
```

Le traitement est lancé par la tâche Airflow `regrouper` du DAG `collecte`,
toutes les 30 minutes :

```text
migrer → sync_sources → collecter → traiter → controler → regrouper → rapport
```

| Élément | Fichier |
|---|---|
| Paramètres | `config/clustering.yaml` |
| Embeddings et cache | `mlops/embeddings.py` |
| Méthodes, métriques, nommage | `mlops/clustering.py` |
| Sélection, enregistrement des runs | `mlops/pipeline.py` |
| Ligne de commande | `mlops/__main__.py` |
| Tables | `sql/migrations/V004__clustering.sql` |
| Tests | `tests/test_embeddings.py`, `tests/test_clustering.py` |

## 2. Données d'entrée

- Source : table `articles_propres`, produite par le traitement qualité (TD4).
- Fenêtre : 24 heures glissantes, sur `publie_le`, ou `recupere_le` si la
  date de publication est absente.
- Texte utilisé : `titre` + `extrait`, et rien d'autre. Ni texte intégral, ni
  image, ni donnée personnelle.

## 3. Modèle d'embedding

| | |
|---|---|
| Modèle | `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` |
| Dimension | 384 |
| Exécution | CPU, sans clé API |
| Normalisation | L2, appliquée avant le regroupement (`normalize_embeddings: true`) |

Raisons du choix : modèle multilingue adapté au français, léger, rapide sur
CPU et gratuit.

**Cache.** Un fichier JSON par article dans `data/cache/embeddings/<modèle>/`,
avec le modèle et l'empreinte SHA-256 du texte. Si le titre ou l'extrait
change, l'empreinte change et le vecteur est recalculé. Sinon, il est réutilisé.
Changer de modèle crée un nouveau dossier de cache sans toucher à l'ancien.

La normalisation est faite au moment du regroupement et non dans le cache :
les vecteurs déjà calculés restent valides.

## 4. Méthode retenue : HDBSCAN

**Décision du 13/12/2026 : HDBSCAN est la méthode principale.**

```yaml
clustering:
  method: hdbscan

comparison:
  hdbscan:
    min_cluster_size: 3

filters:
  min_sources: 2

naming:
  top_terms: 3
```

- Un thème regroupe **au moins 3 articles** proches.
- Un thème doit être repris par **au moins 2 sources** distinctes. Sinon, ses
  articles sont renvoyés au bruit.
- Les articles isolés ne sont affectés à aucun thème (`label = -1`).
- Aucun nombre de thèmes ni seuil de distance n'est fixé : la méthode
  s'adapte au volume de chaque journée.

À chaque passage, le pipeline exécute aussi K-Means, DBSCAN et Agglomerative
pour la comparaison, soit **4 runs par passage**. Le champ `method` est
déclaratif.

> **Pour les étapes suivantes (TD6, publication),** les thèmes à utiliser sont
> ceux du **dernier run dont `methode = 'hdbscan'`**, pas du dernier run tout
> court.

Quand la comparaison ne sera plus utile, il suffira de laisser `hdbscan` seul
dans `comparison.methods`.

### Nommage des thèmes

Pour chaque thème, TF-IDF sur `titre + extrait` :

1. les mots-outils, verbes courants, jours, mois et rubriques de presse
   (« direct », « replay »…) sont ignorés ;
2. un terme doit apparaître dans au moins 2 articles du thème ;
3. les 3 termes les plus caractéristiques forment le nom
   (ex. `Usine · Serbie · Morts`).

Si aucun terme n'est commun à 2 articles, le thème s'appelle `Thème N`. Cela
signale presque toujours un faux thème (voir § 7.3).

## 5. Méthodes comparées

| Méthode | Principe | Paramètres | Bruit |
|---|---|---|---|
| **HDBSCAN** | densité, seuil adaptatif | `min_cluster_size: 3` | oui |
| K-Means | nombre de groupes fixé | `n_clusters: 8`, `random_state: 42` | non |
| DBSCAN | densité, seuil fixe | `eps: 0.8`, `min_samples: 3` | oui |
| Agglomerative | fusion hiérarchique | `n_clusters: 8`, `linkage: ward` | non |

Le filtre multi-sources s'applique à HDBSCAN et DBSCAN. K-Means et
Agglomerative affectent chaque article à un thème par construction : leur
retirer des thèmes fausserait la comparaison.

`eps: 0.8` a été choisi par balayage de 0,5 à 0,9 sur deux journées. Sur des
vecteurs normalisés, il correspond à une similarité cosinus ≥ 0,68.

Balayage avec `min_samples=3` :

| eps | Similarité min. | 12/11 thèmes / bruit / silh. | 13/12 thèmes / bruit / silh. |
|---:|---:|---|---|
| 0,5 | 0,88 | 3 / 96 % / 0,66 | 3 / 95 % / 0,62 |
| 0,6 | 0,82 | 8 / 91 % / 0,55 | 5 / 86 % / 0,48 |
| 0,7 | 0,76 | 14 / 82 % / 0,42 | 8 / 80 % / 0,40 |
| **0,8** | **0,68** | **19 / 69 % / 0,32** | **12 / 72 % / 0,35** |
| 0,9 | 0,60 | 19 / 53 % / 0,18 | 11 / 62 % / 0,19 |

À 0,9, un groupe fourre-tout apparaît (59 articles le 12/11, 42 le 13/12).
En dessous de 0,8, seuls les quasi-doublons sont regroupés.

## 6. Métriques et traçabilité

### Métriques enregistrées pour chaque run

| Métrique | Sens |
|---|---|
| `nombre_articles` | articles de la fenêtre |
| `nombre_themes` | groupes trouvés, sans compter le bruit |
| `taille_mediane` | taille typique d'un thème |
| `part_bruit` | part d'articles sans thème |
| `silhouette` | séparation des groupes, de −1 à 1, calculée sans le bruit |

### Traçabilité

La table `runs` contient une ligne par méthode et par passage, avec : dates
de début et de fin, fenêtre analysée, `hash_entree` (empreinte des articles et
de leurs textes), modèle et version, méthode, paramètres complets en JSON
(clustering, comparaison, filtres, normalisation) et métriques.

| Table | Contenu |
|---|---|
| `runs` | une ligne par run |
| `themes` | thèmes nommés d'un run (`run_id`, `nom`, `taille`) |
| `articles_themes` | affectation de chaque article (`theme_id` vide si bruit) |

Grâce à ces trois tables, on peut toujours savoir quel run a produit un thème
donné, avec quelles données et quels paramètres.

### Où consulter les résultats

Avec Docker, les résultats sont dans **MySQL**. Le fichier `data/gazette.db`
(SQLite) ne reçoit que les commandes lancées hors Docker sans `DATABASE_URL`.

```powershell
# Derniers runs
docker compose exec airflow bash -c "cd /opt/gazette && python -m mlops runs --limit 4"

# Thèmes du dernier run HDBSCAN
docker compose exec mysql mysql -ugazette -pgazette gazette_db -e "SELECT nom, taille FROM themes WHERE run_id = (SELECT id FROM runs WHERE methode='hdbscan' ORDER BY termine_le DESC LIMIT 1) ORDER BY taille DESC;"

# Lancer un regroupement à la main
docker compose exec airflow bash -c "cd /opt/gazette && python -m mlops cluster"
```

Pour un client graphique : hôte `127.0.0.1`, port `3307`, base `gazette_db`,
utilisateur et mot de passe `gazette`.

## 7. Résultats et analyse de deux journées

### 7.1. Bug corrigé : vecteurs non normalisés

Le premier run (12/11/2026) donnait **100 % de bruit pour DBSCAN**. La
configuration déclarait `normalize_embeddings: true`, mais aucune ligne de
code ne l'appliquait. Les vecteurs avaient une norme d'environ 3, et la distance
au plus proche voisin valait environ 2,4, bien au-delà de `eps=0.5`. Après
normalisation, la distance euclidienne correspond à la distance cosinus et
DBSCAN forme des groupes. Un test couvre la normalisation.

### 7.2. Comparaison des méthodes

Avec les vecteurs normalisés et les paramètres actuels :

| Méthode | 12/11 (360 art.) thèmes / bruit / silh. | 13/12 (294 art.) thèmes / bruit / silh. |
|---|---|---|
| **HDBSCAN** | 27 / 54 % / 0,23 | 19 / 58 % / 0,24 |
| K-Means k=8 | 8 / 0 % / 0,06 | 8 / 0 % / 0,06 |
| DBSCAN eps=0.8 | 19 / 69 % / 0,32 | 11 / 77 % / 0,39 |
| Agglomerative | 8 / 0 % / 0,05 | 8 / 0 % / 0,05 |

Les chiffres HDBSCAN du 12/11 sont mesurés avant le filtre multi-sources.
Ceux du 13/12 viennent d'un run complet dans le conteneur Airflow.

**Pourquoi K-Means a été écarté.** Il range chaque article dans l'un des
8 groupes, même un fait divers isolé. Il crée ainsi chaque jour un groupe
fourre-tout de 92 à 139 articles, au nom absurde (`Ans · Été · Ont ·
Novembre`). Augmenter `k` ne suffit pas : à k=60, la silhouette ne dépasse
pas 0,12.

**Pourquoi HDBSCAN plutôt que DBSCAN.** La qualité est comparable, mais HDBSCAN
laisse 15 à 20 points de bruit en moins et n'a pas besoin d'un `eps` fixe, qui
pourrait ne plus convenir un jour plus chargé.

### 7.3. Cohérence des thèmes HDBSCAN (lecture du run du 13/12, 12h37)

Les 133 articles des 22 thèmes ont été lus un par un. Environ **86 %**
(114/133) sont dans le bon thème.

**Très cohérents (un seul événement, aucun intrus) :** Miss France (17/17),
explosion d'une usine en Serbie (10/10), ralliement des Écologistes à Mélenchon
(10/10), Marion Wagon (6/6), prêt de l'État à Duralex (5/5), nouveaux
cardinaux de Léon XIV (3/3), parc de Washington et Trump (3/3), manifestations
contre CNews (3/3), exclusion d'un rugbyman bayonnais (3/3).

**Corrects mais mélangés :**

| Thème | Bien placés | Intrus |
|---|---:|---|
| Stade Toulousain | 9/13 | biathlon, ski, football : devenu « sport » |
| Art brut | 7/11 | sapin, saphir, tracteurs, foie gras : attirés par « Noël » |
| Mitterrand · Mort | 4/8 | trois décès différents |
| Incendie | 2/4 | cheminée, « École du feu » |
| Vinci · Tarifs | 2/3 | tarifs de l'assurance auto |
| Géminides | 2/3 | météo (« pluie ») |

**Incohérent :** `Thème 5` réunit l'Église, le narcotrafic et le procès d'un
volailler. Les trois articles n'ont aucun mot commun.

## 8. Limites et hypothèses

1. **Le modèle capte le champ lexical, pas l'événement.** Les intrus partagent
   un mot ou une ambiance (« Noël », « feu », « mort », « tarifs ») sans
   raconter le même fait. Le modèle MiniLM, léger, distingue mal deux sports
   ou deux décès.
2. **Les petits thèmes sont fragiles.** Avec 3 articles, un intrus en
   représente un tiers.
3. **Des noms peu parlants.** TF-IDF choisit parfois des mots génériques :
   le thème Duralex s'appelle `Millions Euros · Millions · Euros`, le thème
   CNews `000 · Personnes · 000 000`.
4. **58 % des articles n'ont pas de thème.** C'est voulu : un sujet couvert
   par un seul média n'est pas un thème de revue de presse. Ces articles
   n'apparaissent cependant pas dans les thèmes du jour.
5. **La silhouette mesure la géométrie, pas la qualité éditoriale.** La
   lecture des thèmes, ou une mesure par sources, reste nécessaire.
6. **Un seul passage analysé en détail.** Les conclusions reposent sur deux
   journées ; elles sont à confirmer sur une période plus longue.

## 9. Pistes d'amélioration (TD6)

| Piste | Effort | Effet attendu |
|---|---|---|
| Supprimer les thèmes sans terme commun (`Thème N`) | faible | supprime les faux thèmes |
| Nommer à partir des titres seulement, avec les entités (Duralex, Serbie) | faible | noms lisibles |
| Donner plus de poids au titre qu'à l'extrait | faible | moins d'intrus liés au style |
| Modèle plus précis (`multilingual-e5-base`, `paraphrase-multilingual-mpnet-base-v2`) | moyen | meilleure séparation des événements ; 2 à 3 fois plus lent sur CPU |
| Mesure de cohérence par sources et lecture d'un échantillon chaque jour | moyen | suivi de la qualité au-delà de la silhouette |
| Garder `hdbscan` seul dans `comparison.methods` | faible | passage plus rapide, base plus légère |

## 10. Reproduire

```powershell
Set-Location 'C:\Users\rayan\Desktop\projet mlops 2\PROJET_M2_OPS'

# Tests (102 passés au 13/12/2026)
pytest -p no:asyncio -q

# Pipeline complet avec Docker
docker compose up -d --build
# puis Airflow sur http://localhost:8080, DAG « collecte », bouton ▶
```

Les dossiers `mlops/`, `config/` et `dags/` sont montés dans le conteneur :
une modification du code ou du YAML s'applique au passage suivant, sans
reconstruire l'image. Seul un changement de dépendances
(`airflow.Dockerfile`) demande `docker compose up -d --build`.

## 11. Évaluation de chaque run (TD6)

Après chaque regroupement, le run reçoit un **verdict**, enregistré dans
`runs.verdict`, avec ses raisons dans `runs.motifs`. Les seuils sont dans
`config/evaluation.yaml` ; le code est dans `mlops/evaluation.py`.

| Verdict | Condition | Conséquence |
|---|---|---|
| `recale` | un seuil de **refus** est franchi | métriques gardées dans `runs`, **aucun thème écrit** |
| `revue` | la même alerte de **vigilance** franchie 2 jours de suite (dérive) | thèmes écrits, run signalé |
| `candidat` | aucun refus, pas de dérive | thèmes écrits |

**Seuils de refus :** moins de 50 articles, moins de 5 thèmes, plus de 80 % de
bruit, un thème qui dépasse 10 % des articles, silhouette inférieure à 0,15.

**Seuils de vigilance (dérive) :** moins de 150 articles, plus de 70 % de
bruit, un thème qui dépasse 7 % des articles, silhouette inférieure à 0,20.
Chaque run enregistre ses alertes dans `runs.alertes`. Le run suivant les
compare à celles de la veille pour la même méthode.

Les valeurs sont tirées des mesures du § 7. Un bon run HDBSCAN passe sans
alerte. K-Means (silhouette 0,05, thème géant) est recalé. DBSCAN (76 % de
bruit) déclenche une alerte de vigilance, qui deviendra `revue` si elle se
répète le lendemain.

Exemple réel du 13/12/2026 (325 articles) :

```text
Methode        Articles  Themes  Mediane  Bruit   Silhouette  Verdict   Run
hdbscan             325      21      5.0   59.1%       0.264  candidat  ...-hdbscan-69aa7db7
kmeans              325       8     44.5    0.0%       0.052  recale    ...-kmeans-e30ed231
               ↳ plus gros thème 20.6% > 10.0%
               ↳ silhouette 0.052 < 0.150
dbscan              325      13      4.0   76.0%       0.387  candidat  ...-dbscan-9274cd37
agglomerative       325       8     32.5    0.0%       0.042  recale    ...-agglomerative-03eb109a
```

Un run recalé ne fait pas échouer la tâche Airflow `regrouper` : il est tracé,
et le rapport qualité doit partir quand même. Si le run **principal** (HDBSCAN)
est recalé, la commande l'affiche en avertissement.

### Relecture d'un échantillon

Les métriques ne disent pas si un article est dans le bon thème. Une personne
relit donc un échantillon de 10 articles tirés au hasard dans le dernier run
HDBSCAN non recalé :

```powershell
docker compose exec airflow bash -c "cd /opt/gazette && python -m mlops relire --par <prenom>"
docker compose exec airflow bash -c "cd /opt/gazette && python -m mlops relectures"
```

Chaque réponse (`o` : bien placé, `n` : mal placé) est enregistrée dans la
table `relectures` (run, article, thème, jugement, date, relecteur). Le bilan
est comparé à `echantillon.part_bien_places_min` (70 %). `--graine` rejoue le
même tirage.

### Consulter les verdicts

```sql
SELECT methode, verdict, motifs, termine_le FROM runs
WHERE verdict IS NOT NULL ORDER BY termine_le DESC LIMIT 8;
```

## 12. Registre des versions et retour arrière (TD6)

### Principe

Une **version** est un jeu de réglages du regroupement : le contenu de
`config/clustering.yaml`, identifié par l'empreinte SHA-256 de son contenu.
Le code est dans `mlops/registre.py`, les tables dans
`sql/migrations/V006__registre.sql`.

| Statut | Sens |
|---|---|
| `candidat` | évaluée, son run principal a passé les seuils : promouvable |
| `recale` | évaluée, son run principal a été recalé : promotion refusée |
| `production` | **la** version en service (une seule à la fois) |
| `retiree` | a été en production, remplacée depuis |

**Le pipeline lit la version en production au démarrage**, et non le
fichier `config/clustering.yaml`. Modifier le fichier ne change donc rien en
production tant que la nouvelle version n'est pas promue. Au tout premier
démarrage, le contenu du fichier devient `v1` en production (action
`initialisation`, le 13/12/2026).

Chaque run enregistre la version qui l'a produit (`runs.version`). Chaque
changement de version en service est tracé dans `registre_evenements` (date,
action, version, version remplacée, auteur, motif).

### Quelle version tourne ce matin ?

```sql
SELECT version, promue_le, promue_par FROM versions_modele WHERE statut = 'production';
```

ou `python -m mlops en-service`.

### Cycle de vie d'une version

```text
config modifiée ──► python -m mlops cluster --config <fichier>
                         │  (évaluation : runs tracés, version enregistrée)
                         ├─► run principal recalé ──► statut « recale » : rien ne change
                         └─► run principal OK ─────► statut « candidat »
                                                         │
                         python -m mlops promouvoir vN ◄─┘
                                                         ▼
                                              « production », l'ancienne « retiree »
                                                         │
                         python -m mlops retour-arriere ─┘  (revient à la précédente)
```

### Commandes

```powershell
docker compose exec airflow bash -c "cd /opt/gazette && python -m mlops en-service"
docker compose exec airflow bash -c "cd /opt/gazette && python -m mlops versions"
docker compose exec airflow bash -c "cd /opt/gazette && python -m mlops cluster --config config/<essai>.yaml"
docker compose exec airflow bash -c "cd /opt/gazette && python -m mlops promouvoir v2 --par <nom> --motif '<raison>'"
docker compose exec airflow bash -c "cd /opt/gazette && python -m mlops retour-arriere --par <nom> --motif '<raison>'"
```

`retour-arriere` remet en production la version que l'actuelle avait
remplacée. Lancé une seconde fois, il revient à la version de départ.
Promouvoir une version recalée, inconnue ou déjà en production est refusé.

## 13. Promotion par la CI (TD6)

```text
branche + PR (config/clustering.yaml modifié)
        │
        ▼  GitHub Actions (.github/workflows/ci.yml)
   tests ── pytest
   evaluer ── python -m mlops evaluer-reference
              config de la branche × jeu de référence × seuils d'évaluation
              run principal recalé ⇒ CI en échec ⇒ merge bloqué
        │
        ▼  merge dans main, puis git pull sur la machine qui fait tourner Airflow
   DAG : … controler → deployer → regrouper → rapport
              deployer : configuration jamais vue ⇒ évaluée sur les articles du
              jour ⇒ promue (journal : « promotion … par deploiement »)
              configuration déjà connue ⇒ rien
```

### Le jeu de référence

La CI n'a accès ni à MySQL ni au cache d'embeddings. Le fichier
`tests/fixtures/reference.json.gz` contient une journée d'articles propres
(titre, extrait, source) et leurs vecteurs : 336 articles, 24 h avant le
13/12/2026 14:00 UTC, environ 540 Ko. La CI évalue donc une configuration en
quelques secondes, sans télécharger le modèle. La règle de dérive n'est pas
appliquée en CI, puisqu'elle n'a qu'une journée de données.

Pour le régénérer depuis MySQL :

```powershell
$env:DATABASE_URL = "mysql+pymysql://gazette:gazette@127.0.0.1:3307/gazette_db"
python -m mlops exporter-reference
```

Changer de modèle d'embedding demande de régénérer le jeu. Sinon,
l'évaluation refuse de tourner.

### Le déploiement

`python -m mlops deployer` (tâche Airflow `deployer`) promeut le contenu de
`config/clustering.yaml` **seulement si le registre ne le connaît pas
encore** et si son run sur les articles du jour passe les seuils. Une
configuration déjà connue n'est jamais re-promue. Ainsi, après un
`retour-arriere` manuel, le déploiement ne réinstalle pas de force la version
écartée.

### Protection de la branche main

Pour que la CI bloque vraiment un mauvais changement, le propriétaire du dépôt
doit activer, dans GitHub (Settings → Branches → Add rule pour `main`) :
« Require a pull request before merging » et « Require status checks to pass »,
avec les vérifications **Tests** et **Évaluation de la configuration**.
