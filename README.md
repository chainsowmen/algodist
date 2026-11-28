# Prototype de stockage distribué : Reed-Solomon et LRC

Projet d'algorithmique distribuée : un coordinateur (nœud central) répartit
chaque fichier sur N = k + m nœuds de stockage. Le fichier reste lisible
tant qu'au plus **m** nœuds sont en panne.

Le projet compare deux codes correcteurs sur les mêmes 10 nœuds :
**Reed-Solomon RS(6, 4)** et **LRC(6, 2, 2)** (codes à reconstruction
locale, comme dans Azure). Le choix se fait fichier par fichier depuis le
site, et des métriques permettent de les comparer. Voir la partie
[Codage LRC et comparaison](#codage-lrc-et-comparaison-avec-reed-solomon)
à la fin de ce document.

Tout est simulé dans un seul programme Python (pas de réseau). Seule la
bibliothèque standard est utilisée pour les maths ; matplotlib sert
uniquement au graphique.

## L'algorithme en bref

1. **Découpage** : le fichier est coupé en k morceaux de même taille
   (avec des zéros à la fin si besoin : le *padding*). La taille réelle est
   mémorisée pour retirer ce padding à la lecture.
2. **Encodage** : on multiplie le vecteur des k morceaux par une
   *matrice de distribution* F de taille (k+m) × k. Les k premières lignes
   de F sont l'identité, donc les k premiers morceaux codés sont les données
   elles-mêmes (code *systématique*) ; les m suivants sont des parités.
3. **Stockage** : le morceau i est envoyé sur le nœud i.
4. **Décodage** : avec n'importe quels k morceaux survivants, on prend les
   k lignes correspondantes de F, on inverse cette sous-matrice (Gauss-Jordan)
   et on retrouve les données : `D = A'^-1 × C'`.
5. **Réparation** : un nœud remplacé récupère son morceau en décodant les
   données, puis en réappliquant sa ligne de F.
6. **Mise à jour** : si le morceau de données j change, chaque parité est
   corrigée sans tout réencoder : `P_i' = P_i + F[k+i][j] × (D_j' − D_j)`.

### Pourquoi GF(2^8) ?

Les calculs se font dans le corps de Galois à 256 éléments : un élément =
un octet. L'addition est un XOR, la multiplication utilise des tables de
logarithmes (`gflog` / `gfilog`) construites avec le polynôme primitif
`0x11D`. Toutes les opérations restent dans [0, 255] et chaque élément non
nul a un inverse, ce qui permet de résoudre des systèmes linéaires.

### Pourquoi la matrice de Plank & Ding (2003) ?

Le tutoriel d'origine (Plank, CS-96-332) proposait une matrice dont
certaines sous-matrices k × k ne sont pas inversibles : certaines
combinaisons de pannes étaient irrécupérables. La correction (Plank & Ding,
CS-03-504) part d'une matrice de Vandermonde `V[i][j] = i^j` — dont toute
sous-matrice k × k est inversible — puis applique des **opérations sur les
colonnes** pour que le haut devienne l'identité. Les opérations sur les
colonnes conservent l'inversibilité de toutes les sous-matrices, donc le
code tolère vraiment *n'importe quelles* m pannes. Le test
`test_toute_sous_matrice_inversible` le vérifie exhaustivement.

## Organisation des fichiers

| Fichier           | Rôle |
|-------------------|------|
| `corps_galois.py` | Arithmétique GF(2^8) : addition, multiplication, division, inverse |
| `matrice.py`      | Produit matrice × vecteur, inversion par Gauss-Jordan |
| `codage.py`       | Classe de base `Codage` (interface commune), `fabrique_codage("rs" / "lrc")` |
| `reed_solomon.py` | Classe `ReedSolomon(k, m)` : matrice de distribution, `encoder`, `decoder` |
| `lrc.py`          | Classe `LRC(k, l, r)` : parités locales (XOR) et globales, réparation locale |
| `noeud.py`        | Classe `Noeud` : stocke des morceaux, peut tomber en panne |
| `central.py`      | Classe `Central` : écriture, lecture, réparation, mise à jour delta |
| `simulation.py`   | Scénarios commentés + Monte Carlo + graphique |
| `tests/`          | Tests unitaires (`unittest`) : RS, LRC, interface commune, métriques |
| `benchmark.py`    | Benchmark RS / LRC (1 Ko, 1 Mo, 10 Mo) + Monte Carlo -> `resultats.csv`, `benchmark_*.png` |
| `noeud/`          | Version Docker : nœud de stockage HTTP (`noeud.py`, `Dockerfile`) |
| `central/`        | Version Docker : coordinateur HTTP (`central.py`), interface web (`interface.html`, `comparaison.html`), métriques (`metriques.py`), journal des requêtes, pilotage Docker |
| `docker-compose.yml` | Version Docker : 1 central + 10 nœuds, un volume par nœud |
| `scenarios.py`    | Version Docker : 5 scénarios de pannes + graphiques |

## Lancer le code

Python 3.8 ou plus récent ; matplotlib pour le graphique
(`pip install matplotlib`).

```bash
python -m unittest discover -s tests -v   # 53 tests unitaires (RS + LRC)
python simulation.py     # scénarios + graphique taux_reussite.png
```

Une panne simule la perte du disque : les morceaux du nœud sont effacés,
la réparation doit donc vraiment les recalculer.

## Exemple de sortie (`python simulation.py`)

```
======================================================================
Scénario 1 : écriture puis pannes tolérées (k=4, m=2)
======================================================================
  SHA-256 d'origine : e81d1e3c29bf4d1f...
[Central] Écriture de 'rapport.txt' (341 octets) : 4 morceaux de données + 2 de parité, 86 octets chacun
[Central] Nœud 0 en panne !
[Central] Lecture de 'rapport.txt' : morceaux absents [0]
[Central] Morceaux de données [0] reconstruits par décodage
  SHA-256 relu : e81d1e3c29bf4d1f... -> IDENTIQUE
[Central] Nœud 2 en panne !
[Central] Lecture de 'rapport.txt' : morceaux absents [0, 2]
[Central] Morceaux de données [0, 2] reconstruits par décodage
  SHA-256 relu : e81d1e3c29bf4d1f... -> IDENTIQUE
[Central] Nœud 0 remplacé, reconstruction de ses morceaux...
[Central]   'rapport.txt' : morceau 0 reconstruit à partir des morceaux [1, 3, 4, 5]
[Central] Nœud 2 remplacé, reconstruction de ses morceaux...
[Central]   'rapport.txt' : morceau 2 reconstruit à partir des morceaux [0, 1, 3, 4]
  Morceaux reconstruits identiques aux originaux : OK
[Central] Lecture de 'rapport.txt' directe (aucun décodage nécessaire)
  SHA-256 relu : e81d1e3c29bf4d1f... -> IDENTIQUE

======================================================================
Scénario 2 : 3 pannes (au-delà de la tolérance m=2)
======================================================================
[Central] Écriture de 'rapport.txt' (341 octets) : 4 morceaux de données + 2 de parité, 86 octets chacun
[Central] Nœud 0 en panne !
[Central] Nœud 4 en panne !
[Central] Nœud 5 en panne !
[Central] Lecture de 'rapport.txt' : morceaux absents [0, 4, 5]
[Central] ÉCHEC de lecture de 'rapport.txt' : Seulement 3 morceau(x) disponible(s), il en faut au moins 4
  Échec propre, exception attrapée : ErreurLecture(Seulement 3 morceau(x) disponible(s), il en faut au moins 4)

======================================================================
Scénario 3 : mise à jour d'un morceau avec la formule delta
======================================================================
[Central] Écriture de 'rapport.txt' (341 octets) : 4 morceaux de données + 2 de parité, 86 octets chacun
[Central] Mise à jour de 'rapport.txt', morceau 1 (formule delta)
[Central]   Parité du nœud 4 mise à jour
[Central]   Parité du nœud 5 mise à jour
  Parités delta == parités d'un réencodage complet : OK
[Central] Nœud 1 en panne !
[Central] Nœud 2 en panne !
[Central] Lecture de 'rapport.txt' : morceaux absents [1, 2]
[Central] Morceaux de données [1, 2] reconstruits par décodage
  SHA-256 relu : a11758d4f2b4e2f3... -> IDENTIQUE

======================================================================
Scénario 4 : Monte Carlo (1000 essais, pannes aléatoires)
======================================================================
  Pannes | Essais | Réussites |    Taux
  ---------------------------------------
       0 |    136 |       136 |  100.0%
       1 |    156 |       156 |  100.0%
       2 |    134 |       134 |  100.0%
       3 |    153 |         0 |    0.0%
       4 |    139 |         0 |    0.0%
       5 |    128 |         0 |    0.0%
       6 |    154 |         0 |    0.0%
  Graphique enregistré dans taux_reussite.png

Simulation terminée.
```

Le résultat du Monte Carlo illustre la propriété **MDS** (*Maximum Distance
Separable*) : 100 % de réussite jusqu'à m pannes, 0 % au-delà, quels que
soient les nœuds touchés. Avec la matrice incorrecte de 1996, pour
certains paramètres (k, m), des combinaisons de pannes pourtant ≤ m
deviennent irrécupérables.

![Taux de réussite](taux_reussite.png)

## Limites du prototype

- Version locale : pas de réseau ni de concurrence (voir la version Docker ci-dessous).
- La mise à jour exige que le nœud de données concerné soit vivant.
- Les performances ne sont pas visées : les calculs se font octet par
  octet en Python pur, pour rester lisibles.

---

# Simulation distribuée avec Docker

La même logique Reed-Solomon (`corps_galois.py`, `matrice.py`,
`reed_solomon.py`, réutilisés tels quels) tourne cette fois sur
**11 conteneurs** qui communiquent en HTTP : un central et 10 nœuds de
stockage, avec **k = 6** morceaux de données et **m = 4** parités. Le
système tolère donc **4 pannes** quelconques. Chaque fichier peut aussi être
codé en **LRC(6, 2, 2)** : voir [la dernière partie](#codage-lrc-et-comparaison-avec-reed-solomon).

## Architecture

```
                 machine hôte
   scenarios.py ──── HTTP localhost:8000 ────┐
        │                                    │
        │ docker stop / start / exec         ▼
        │                        ┌────────────────────────┐
        │                        │ central  (Flask :8000) │  volume meta_central
        │                        │ découpe, encode,       │  -> /meta/metadonnees.json
        │                        │ décode, répare         │     (taille d'origine)
        │                        └───────────┬────────────┘
        │              réseau Docker "reseau_stockage" (HTTP, timeout 1 s)
        │    ┌──────────┬──────────┬─────────┴──┬────────────┬────────────┐
        ▼    ▼          ▼          ▼            ▼            ▼            ▼
     ┌──────────┐ ┌──────────┐       ┌──────────┐ ┌──────────┐       ┌───────────┐
     │ noeud1   │ │ noeud2   │  ...  │ noeud6   │ │ noeud7   │  ...  │ noeud10   │
     │ morceau0 │ │ morceau1 │       │ morceau5 │ │ morceau6 │       │ morceau9  │
     │ (donnée) │ │ (donnée) │       │ (donnée) │ │ (parité) │       │ (parité)  │
     └────┬─────┘ └────┬─────┘       └────┬─────┘ └────┬─────┘       └────┬──────┘
     donnees_noeud1  donnees_noeud2  donnees_noeud6  donnees_noeud7  donnees_noeud10
       (/data)         (/data)          (/data)         (/data)         (/data)
```

- **Nœud** (`noeud/noeud.py`) : simple casier à morceaux, sans aucune
  connaissance de Reed-Solomon.
  `PUT /morceau/<nom>`, `GET /morceau/<nom>` (404 si absent),
  `GET /sante`, `GET /liste`.
- **Central** (`central/central.py`, port 8000) :
  - `POST /fichier/<nom>` : découpe en 6 (avec padding), encode en 10
    morceaux, envoie le morceau *i* à `noeud{i+1}`, mémorise la taille
    d'origine ;
  - `GET /fichier/<nom>` : interroge les 10 nœuds en parallèle (timeout
    1 s), ignore les nœuds morts, décode à partir de 6 morceaux, retire le
    padding. S'il manque des morceaux : HTTP 503 avec un message clair ;
  - `GET /etat` : nœuds vivants / morts ;
  - `POST /reparer` : pour chaque fichier, recrée les morceaux absents des
    nœuds *vivants* (`ReedSolomon.reconstruire_morceau`).

Le central journalise tout : `docker logs -f central` affiche par exemple
`[Central] noeud4 ne répond pas` ou
`[Central] 'fichier_test.bin' : morceau 2 reconstruit sur noeud3`.

## Lancer

Prérequis : Docker avec Docker Compose, et sur la machine hôte
`pip install requests matplotlib`.

```bash
docker compose up --build -d     # construit et démarre les 11 conteneurs
docker compose ps                # vérifier que tout est "running"
python scenarios.py              # exécute les 5 scénarios
docker compose down -v           # tout arrêter et supprimer les volumes
```

Essayer l'API à la main :

```bash
curl -X POST --data-binary @README.md localhost:8000/fichier/readme.md
curl localhost:8000/etat
docker stop noeud2 noeud7
curl localhost:8000/fichier/readme.md -o relu.md
docker start noeud2 noeud7
curl -X POST localhost:8000/reparer
```

> **Windows avec Docker dans WSL** : lancer les commandes depuis WSL
> (`cd /mnt/c/.../stockage_reed_solomon`), ou garder `python` sous Windows
> en indiquant la commande docker :
> `$env:COMMANDE_DOCKER = "wsl -d kali-linux docker"; python scenarios.py`.

## Interface web : piloter la simulation à la main

Une fois les conteneurs lancés, ouvrir **http://localhost:8000** dans le
navigateur du PC. La page (`central/interface.html`, servie par le central)
permet de :

1. **voir les 10 nœuds** (en ligne / en panne, rôle, nombre de morceaux) et
   les **mettre en panne** ou les **redémarrer** un par un (vrai
   `docker stop` / `docker start`), ou **vider leur disque** ;
2. **choisir l'algorithme** (Reed-Solomon ou LRC) puis **un fichier** sur le
   PC, et l'envoyer au central (5 Mo max) ;
3. voir la **liste des fichiers stockés** ;
4. **récupérer** un fichier et l'**afficher** (image, texte, PDF, audio,
   vidéo, sinon vidage hexadécimal), avec le nombre de morceaux reçus, les
   nœuds morts, les morceaux reconstruits par décodage et la vérification
   SHA-256 par rapport au fichier envoyé ;
5. suivre **en direct chaque requête HTTP envoyée aux nœuds** (`PUT` /
   `GET`, nœud, résultat `200` / `404 absent` / `ne répond pas`, octets,
   durée), regroupées par action ;
6. lancer la **réparation** des morceaux manquants.

Exemple à essayer : envoyer une image, mettre 4 nœuds en panne, la
récupérer (elle s'affiche grâce aux parités), en mettre un 5ᵉ en panne
(échec propre), redémarrer les nœuds, vider un disque, puis « Réparer ».

Pour piloter Docker, le central a accès au socket Docker de la machine
(`/var/run/docker.sock`, monté dans `docker-compose.yml`). C'est pratique
pour une simulation sur sa propre machine, mais cela donne au conteneur un
contrôle total sur Docker : à ne pas reproduire sur un vrai serveur. Les
actions sont de toute façon limitées aux conteneurs `noeud1`…`noeud10`.

Routes ajoutées pour l'interface : `GET /noeuds`, `POST /noeuds/<nom>/panne`,
`POST /noeuds/<nom>/demarrer`, `POST /noeuds/<nom>/vider`, `GET /fichiers`,
`GET /journal?apres=<n>`.

> **Docker dans WSL** : WSL s'éteint quand aucun terminal WSL n'est
> ouvert, et Docker s'arrête avec lui (la page ne répond plus). Garder un
> terminal WSL ouvert pendant la simulation ; grâce à
> `restart: unless-stopped`, les conteneurs repartent tout seuls dès que
> WSL redémarre.

## Les scénarios (`scenarios.py`)

| Test | Ce qui est fait | Attendu |
|------|-----------------|---------|
| 1 | écrire 60 001 octets aléatoires puis relire | SHA-256 identique |
| 2 | `docker stop` 1 nœud, puis 4 nœuds | lecture OK, SHA-256 identique |
| 3 | `docker stop` 5 nœuds | HTTP 503 « il en faut au moins 6 » |
| 4 | vider `/data` de noeud3 (`docker exec`), puis `/reparer` | morceau revenu, octet pour octet identique |
| 5 | 50 essais, 0 à 6 pannes au hasard | 100 % si ≤ 4 pannes, 0 % au-delà ; temps mesurés |

Dans le test 5, quand la panne est récupérable (≤ 4 nœuds), les nœuds
redémarrent avec un disque vide et on mesure le temps de `/reparer`.
Au-delà de 4, on considère une panne temporaire (les disques reviennent
intacts), sinon le fichier serait perdu pour les essais suivants. Tous les
nœuds sont redémarrés à la fin, même si un test échoue.

Graphiques produits : `resultats_taux_reussite.png` et `resultats_temps.png`.

![Taux de réussite (Docker)](resultats_taux_reussite.png)
![Temps de lecture et de réparation](resultats_temps.png)

---

# Codage LRC et comparaison avec Reed-Solomon

## Pourquoi LRC ?

RS(6, 4) tolère n'importe quelles 4 pannes, mais il a un défaut : pour
recréer **un seul** morceau perdu, il faut en lire **6**, c'est-à-dire
transférer l'équivalent du fichier entier. Or, dans un vrai centre de
données, l'immense majorité des pannes ne touche qu'un seul disque à la
fois : c'est donc la réparation d'une panne qui coûte le plus de trafic
réseau.

Les codes **LRC** (*Local Reconstruction Codes*, Huang et al., « Erasure
Coding in Windows Azure Storage », USENIX ATC 2012) ajoutent des parités
**locales** pour que ce cas courant soit bon marché.

## LRC(6, 2, 2) sur les 10 nœuds

`k = 6` morceaux de données, `l = 2` groupes locaux, `r = 2` parités globales :

| Nœud    | noeud1..3     | noeud4..6     | noeud7 | noeud8 | noeud9 | noeud10 |
|---------|---------------|---------------|--------|--------|--------|---------|
| RS(6,4) | D1 D2 D3      | D4 D5 D6      | P1     | P2     | P3     | P4      |
| LRC     | D1 D2 D3 (G1) | D4 D5 D6 (G2) | **P1** = D1⊕D2⊕D3 | **P2** = D4⊕D5⊕D6 | **Q1** | **Q2** |

```
Q1 = a1·D1 + a2·D2 + a3·D3 + b1·D4 + b2·D5 + b3·D6        (dans GF(2^8))
Q2 = a1²·D1 + a2²·D2 + a3²·D3 + b1²·D4 + b2²·D5 + b3²·D6
```

- **1 panne dans un groupe** : le morceau perdu est le XOR des 3 autres
  membres du groupe → **3 lectures** au lieu de 6, et aucune multiplication.
- **Sinon** : on résout le système linéaire avec toutes les parités
  survivantes (locales et globales). `plan_lecture` choisit k morceaux dont
  les lignes de la matrice génératrice sont indépendantes (fonction
  `rang_matrice`, ajoutée à `matrice.py`), puis on inverse comme pour RS.
- **Si c'est impossible**, `ErreurDecodage` explique pourquoi, par exemple :
  `LRC(6,2,2) : pannes irrécupérables (morceaux perdus : D1, D2, D3, P1). Les
  morceaux restants ne donnent que 5 équation(s) indépendante(s) pour 6 inconnues`.

### Choix des coefficients (le point délicat)

On suit la construction de Huang et al. : les `a_i` (groupe 1) sont des
octets dont les 4 bits de poids faible sont nuls (`0x10, 0x20, 0x30`), les
`b_i` (groupe 2) des octets dont les 4 bits de poids fort sont nuls
(`0x01, 0x02, 0x03`). Le cas le plus difficile est 2 pannes dans chaque
groupe (ex. D1, D2, D4, D5) : après utilisation de P1 et P2, le
déterminant du système vaut `(a1+a2)(b1+b2)(a1+a2+b1+b2)`. Une somme de
`a` ne peut jamais être égale à une somme de `b` (les deux ensembles sont
stables par XOR et ne se croisent qu'en 0), donc il n'est jamais nul.

Résultat, vérifié par les tests sur les **1024** ensembles de pannes
possibles : le code est *maximalement récupérable*, c'est-à-dire que :
- **toute** combinaison de 3 pannes est récupérable (le constructeur le vérifie) ;
- **180 sur 210** combinaisons de 4 pannes (85,7 %) le sont. Les 30 autres
  sont exactement celles qu'aucun LRC(6, 2, 2) ne peut récupérer (ex. un
  groupe entier D1, D2, D3, P1) ;
- aucune combinaison de 5 pannes ne l'est (5 inconnues de trop pour 4 parités).

## Interface commune (`codage.py`)

`ReedSolomon` et `LRC` héritent de `Codage`. Le central, le benchmark et
les tests ne savent pas quel code ils utilisent :

| Méthode | Rôle |
|---------|------|
| `encoder(donnees)` | k morceaux → n morceaux codés |
| `plan_lecture(disponibles, voulus)` | quels morceaux lire, **au minimum**, pour obtenir `voulus` |
| `decoder(morceaux)` | → `(données, nombre de morceaux lus)` |
| `reconstruire_morceau(morceaux, index)` | → `(morceau, nombre de morceaux lus)` |
| `surcout()` | n / k |
| `est_recuperable(disponibles)` | vrai si les données peuvent être relues |
| `fabrique_codage("rs" ou "lrc")` | RS(6, 4) ou LRC(6, 2, 2) |

La logique de calcul de Reed-Solomon n'a pas changé. Seule différence
visible : `decoder` et `reconstruire_morceau` renvoient maintenant aussi
le nombre de morceaux lus (`donnees, nb_lus = rs.decoder(...)`).

`plan_lecture` est ce qui rend les mesures honnêtes : le central ne
télécharge **que** les morceaux du plan. Avant, il demandait les 10
morceaux à chaque lecture, ce qui aurait caché l'avantage de LRC.

## Lancer

```bash
docker compose up --build -d                 # 1 central + 10 nœuds
python -m unittest discover -s tests -v      # 53 tests
python benchmark.py                          # ~2 min ; --rapide : sans le fichier de 10 Mo
```

- Site : <http://localhost:8000> ; comparaison : <http://localhost:8000/comparaison>.
- API : `POST /fichier/<nom>?algo=rs|lrc` (sans `algo` : `rs`, comme avant ;
  les fichiers déjà stockés sans algorithme sont considérés comme RS),
  `GET /metriques`, `DELETE /metriques`.

```bash
curl -X POST --data-binary @README.md "localhost:8000/fichier/readme_lrc.md?algo=lrc"
curl -i localhost:8000/fichier/readme_lrc.md -o relu.md     # en-têtes X-Algorithme, X-Morceaux-Lus...
curl localhost:8000/metriques
```

## Démo pas à pas (sur le site)

1. Ouvrir la page **Comparaison** et cliquer sur « Remettre les mesures à zéro ».
2. Sur la page principale, envoyer la même image deux fois : une fois avec
   **Reed-Solomon** (par ex. `photo_rs.jpg`) et une fois avec **LRC**
   (`photo_lrc.jpg`). Les noms doivent être différents, sinon le second
   envoi remplace le premier.
3. **Réparation d'une panne** : « Vider le disque » de `noeud2`, puis
   « Réparer les morceaux manquants ». Dans le journal en direct, le
   fichier RS fait 6 `GET` et le fichier LRC seulement 3 (`noeud1`,
   `noeud3`, `noeud7`).
4. **Ce que RS tolère et pas LRC** : mettre en panne `noeud1`, `noeud2`,
   `noeud3` et `noeud7` (tout le groupe 1). Le résumé affiche « fichiers
   RS : lisible, fichiers LRC : illisible ». Récupérer les deux fichiers :
   RS réussit, LRC échoue avec un message clair.
5. **4 pannes réparties** : redémarrer `noeud3` et `noeud7`, mettre en
   panne `noeud4` et `noeud5` (2 pannes par groupe). Les deux fichiers se
   relisent.
6. Tout redémarrer, « Réparer », puis ouvrir **Comparaison**.

## Lire les métriques

Chaque opération ajoute une ligne à `/meta/metriques.json` (volume
`meta_central`) :

| Champ | Signification |
|-------|---------------|
| `operation` | `ecriture`, `lecture` ou `reparation` (une ligne par fichier réparé) |
| `algo`, `fichier`, `taille` | algorithme, nom et taille d'origine du fichier |
| `temps_encodage_ms`, `temps_decodage_ms` | temps de **calcul** du code seulement (pas le réseau) |
| `morceaux_lus` | morceaux réellement téléchargés depuis les nœuds |
| `octets_transferes` | octets des morceaux : envoyés (écriture), reçus (lecture), reçus + renvoyés (réparation). Les petites requêtes `/sante` et `/liste` ne sont pas comptées |
| `nb_pannes` | nœuds morts + morceaux absents rencontrés pendant l'opération |
| `morceaux_repares` | pour une réparation : nombre de morceaux recréés |
| `succes` | réussite ou échec de l'opération |

`GET /metriques` renvoie :
- `mesure` : pour chaque algorithme, le nombre d'opérations, le taux de
  succès et la moyenne de chaque champ par type d'opération,
  `lectures_reparation_1_panne` (moyenne sur les réparations d'**un seul**
  morceau) et `survie_par_nb_pannes` (lectures réussies selon le nombre de pannes) ;
- `theorique` : surcoût, tolérance garantie, lectures moyennes pour réparer
  1 panne et taux de récupération exact, calculés en essayant toutes les
  combinaisons de pannes ;
- `dernieres` : les 20 dernières opérations.

La page **Comparaison** affiche tout cela en tableau et en graphiques
(Chart.js, chargé depuis un CDN : sans Internet, seuls les tableaux
s'affichent). Les moyennes d'octets et de temps dépendent de la taille des
fichiers : pour comparer, envoyer **les mêmes fichiers** avec les deux
algorithmes.

## Résultats du benchmark (`python benchmark.py`)

Mêmes fichiers aléatoires pour les deux codes, D1 perdu pour le décodage et
la réparation, Python pur sur un PC portable (les temps varient d'une
machine à l'autre, les rapports entre RS et LRC beaucoup moins).
Toutes les valeurs sont dans `resultats.csv`.

| Mesure | RS(6, 4) | LRC(6, 2, 2) |
|---|---:|---:|
| Surcoût de stockage | ×1,67 | ×1,67 |
| Pannes tolérées quelles qu'elles soient | 4 | 3 |
| Lectures pour réparer 1 panne (moyenne sur les 10 morceaux) | 6,0 | 3,6 |
| Lectures pour réparer D1 | 6 | 3 |
| Octets lus pour réparer D1 (fichier de 10 Mo) | 10,00 Mo | 5,00 Mo |
| Encodage (1 Ko) | 2 ms | 2 ms |
| Décodage, D1 perdu (1 Ko) | 1 ms | 48 µs |
| Réparation de D1 (1 Ko) | 1 ms | 51 µs |
| Encodage (1 Mo) | 2,2 s | 2,5 s |
| Décodage, D1 perdu (1 Mo) | 1,4 s | 43 ms |
| Réparation de D1 (1 Mo) | 1,6 s | 42 ms |
| Encodage (10 Mo) | 23,2 s | 23,6 s |
| Décodage, D1 perdu (10 Mo) | 16,2 s | 457 ms |
| Réparation de D1 (10 Mo) | 16,2 s | 443 ms |
| Récupération, 1 panne (Monte Carlo, 1000 essais / exact) | 100 % / 100 % | 100 % / 100 % |
| Récupération, 2 pannes (Monte Carlo, 1000 essais / exact) | 100 % / 100 % | 100 % / 100 % |
| Récupération, 3 pannes (Monte Carlo, 1000 essais / exact) | 100 % / 100 % | 100 % / 100 % |
| Récupération, 4 pannes (Monte Carlo, 1000 essais / exact) | 100 % / 100 % | 84,7 % / 85,7 % |
| Récupération, 5 pannes (Monte Carlo, 1000 essais / exact) | 0 % / 0 % | 0 % / 0 % |

![Temps de calcul](benchmark_temps.png)
![Coût de réparation](benchmark_reparation.png)
![Taux de récupération](benchmark_survie.png)

## Discussion

**Stockage : égalité.** Les deux codes utilisent 10 morceaux pour 6 de
données, soit un surcoût de ×1,67. La comparaison est donc équitable : à
budget disque égal, on échange de la tolérance aux pannes contre de la
réparation bon marché.

**Tolérance aux pannes : avantage RS.** RS(6, 4) est MDS : il tolère
*n'importe quelles* 4 pannes. LRC(6, 2, 2) n'en garantit que 3, et
récupère 85,7 % des cas à 4 pannes (le Monte Carlo trouve ~85 %, en
accord avec le calcul exact). C'est le prix de la localité : sur les 4
parités, 2 ne « voient » qu'un groupe. Les 30 cas perdus sont surtout
« un groupe entier » ou « 3 pannes dans un groupe + une parité globale ».
À 5 pannes, les deux codes échouent toujours. Pour retrouver la
tolérance de RS, il faudrait une parité globale de plus (LRC(6, 2, 3),
11 nœuds, ×1,83).

**Réparation : avantage LRC, et c'est le cas le plus fréquent.** Pour
une panne sur un morceau de données ou une parité locale (8 morceaux sur
10), LRC lit 3 morceaux au lieu de 6 : **deux fois moins de trafic
réseau** (5 Mo au lieu de 10 Mo pour réparer D1 d'un fichier de 10 Mo).
Pour Q1 ou Q2, il faut toutes les données : 6 lectures, comme RS. En
moyenne : 3,6 lectures contre 6, soit **40 % de trafic de réparation en
moins**. Comme la plupart des pannes réelles sont des pannes simples,
c'est ce cas qui compte le plus. Une réparation plus rapide réduit aussi
la durée pendant laquelle le système est fragilisé.

**Temps de calcul.** À l'encodage, les deux codes passent par la même
boucle « matrice × octets » (choix volontaire pour comparer
équitablement) : les temps sont presque identiques (quelques % d'écart,
dans un sens ou dans l'autre selon les exécutions). Les lignes creuses des
parités locales (beaucoup de 0) pourraient être exploitées par une
implémentation optimisée, mais ce n'est pas le cas ici. Au
décodage avec une panne, LRC est **plus de 30 fois plus rapide** : un XOR
de 3 morceaux au lieu d'une inversion de matrice suivie de 36
multiplications par octet. En Python pur, cet écart est énorme ; dans une
implémentation en C, le calcul deviendrait négligeable devant le réseau
et les disques, et c'est le nombre de morceaux lus qui resterait la
différence importante.

**Lecture sans panne : égalité.** Les deux codes sont systématiques : on
lit les 6 morceaux de données et on les recolle, sans aucun calcul.

**Conclusion.** RS est préférable quand on veut la meilleure tolérance
aux pannes pour un surcoût donné (archivage, données froides). LRC est
préférable quand les réparations sont fréquentes et que le réseau est la
ressource limitante, ce qui est le cas des grands centres de données :
c'est pour cette raison qu'Azure l'a adopté.

## Limites

- Les calculs se font octet par octet en Python pur (environ 2 s par Mo
  pour encoder) : c'est lisible, mais lent.
- `metriques.json` est réécrit en entier à chaque opération : très bien
  pour une démo, mais pas pour des millions d'opérations.
- La réparation ne recrée les morceaux que sur les nœuds **vivants** ; un
  nœud en panne sera réparé après son redémarrage.
- Le Monte Carlo utilise de petits fichiers (600 octets) : il vérifie la
  logique de récupération, pas la vitesse.
