# Stockage distribué tolérant aux pannes : Reed-Solomon et LRC

## Sommaire

1. [Présentation et architecture](#1-présentation-et-architecture)
2. [Rappels théoriques](#2-rappels-théoriques)
3. [Installation et lancement](#3-installation-et-lancement)
4. [Utilisation du site et de l'API](#4-utilisation-du-site-et-de-lapi)
5. [Métadonnées](#5-métadonnées)
6. [Mode dégradé](#6-mode-dégradé)
7. [Scénario de démonstration](#7-scénario-de-démonstration)
8. [Benchmark et tests](#8-benchmark-et-tests)
9. [Résultats et discussion RS / LRC](#9-résultats-et-discussion-rs--lrc)
10. [Limites et améliorations possibles](#10-limites-et-améliorations-possibles)
11. [Références](#11-références)

---

## 1. Présentation et architecture

Un **central** découpe chaque fichier en **k = 6** morceaux de données, calcule
**4** morceaux de redondance, et range les **10** morceaux sur **10 nœuds**
de stockage (un morceau par nœud). Tant qu'assez de nœuds répondent, le
fichier se relit à l'identique ; au-delà, le central passe en **mode
dégradé** et rend tout ce qui est encore récupérable.

Deux codes correcteurs sont comparés, au choix pour chaque fichier, avec
le même budget disque (10 morceaux pour 6 de données, surcoût ×1,67) :

| Nœud      | noeud1..3       | noeud4..6       | noeud7 | noeud8 | noeud9 | noeud10 |
|-----------|-----------------|-----------------|--------|--------|--------|---------|
| RS(6, 4)  | D1 D2 D3        | D4 D5 D6        | P1     | P2     | P3     | P4      |
| LRC(6,2,2)| D1 D2 D3 (G1)   | D4 D5 D6 (G2)   | P1 = XOR G1 | P2 = XOR G2 | Q1 | Q2 |

Tout tourne dans **11 conteneurs Docker** qui se parlent en HTTP (Flask,
requests) :

```
                         machine hôte : navigateur, curl, scenarios.py
                                        │ HTTP localhost:8000
                                        ▼
            ┌───────────────────────────────────────────────────────┐
            │ central  (Flask :8000)                                │
            │  découpe, encode (RS ou LRC), décode, mode dégradé,   │  volume meta_central (/meta)
            │  réparation, métriques, site web                      │──  <id>.json   métadonnées
            │                                                       │    metriques.json
            └──────┬─────────────────────────────────────┬──────────┘    references/, restitutions/
                   │ réseau Docker "reseau_stockage"     │ socket Docker
                   │ (PUT/GET /morceau, timeout 1 s)     │ (docker stop / start)
     ┌─────────┬───┴─────┬─────────┬─── ··· ───┬─────────┴─┬───────────┐
     ▼         ▼         ▼         ▼           ▼           ▼           ▼
 ┌───────┐ ┌───────┐ ┌───────┐ ┌───────┐   ┌───────┐   ┌───────┐   ┌────────┐
 │noeud1 │ │noeud2 │ │noeud3 │ │noeud4 │···│noeud7 │···│noeud9 │   │noeud10 │
 │  D1   │ │  D2   │ │  D3   │ │  D4   │   │  P1   │   │ P3/Q1 │   │ P4/Q2  │
 └───────┘ └───────┘ └───────┘ └───────┘   └───────┘   └───────┘   └────────┘
  /data       /data     /data     /data       /data       /data       /data
 (un volume Docker par nœud : donnees_noeud1 .. donnees_noeud10)
```

- Un **nœud** (`noeud/noeud.py`) est un simple casier : `PUT /morceau/<nom>`,
  `GET /morceau/<nom>`, `DELETE /morceau/<nom>`, `GET /sante`, `GET /liste`. Il ne sait rien du codage.
- Le **central** (`central/`) ne stocke aucun morceau, seulement les
  métadonnées. Il lit **le moins possible** : d'abord le plan de lecture du
  code, et tout le reste seulement en mode dégradé.

### Organisation des fichiers

| Fichier | Rôle |
|---------|------|
| `corps_galois.py` | Arithmétique dans GF(2^8) (tables de logarithmes) |
| `matrice.py` | Produit, inversion (Gauss-Jordan), rang, sous-systèmes résolubles |
| `codage.py` | Classe de base `Codage` (interface commune), `fabrique_codage("rs" / "lrc")` |
| `reed_solomon.py` | `ReedSolomon(k, m)`, matrice de Plank & Ding |
| `lrc.py` | `LRC(k, l, r)`, parités locales (XOR) et globales (Huang et al.) |
| `decoupage.py` | Découpage contigu (fichiers) ou en lignes entrelacées (images) |
| `images.py` | Pillow : pixels bruts, interpolation des lignes perdues, PSNR |
| `central/central.py` | API Flask du central |
| `central/metadonnees.py` | Un JSON par fichier, écrit avant tout envoi |
| `central/restitution.py` | Reconstitution du fichier : intact, dégradé ou perdu |
| `central/metriques.py` | Une mesure par opération dans `metriques.json` |
| `central/interface.html`, `comparaison.html` | Le site web |
| `central/pilote_docker.py`, `journal_requetes.py` | Pannes via Docker, journal des requêtes |
| `noeud/` | Nœud de stockage HTTP |
| `benchmark.py` | Benchmark RS / LRC → `resultats.csv`, `benchmark_*.png` |
| `scenarios.py` | Scénarios de pannes sur les vrais conteneurs |
| `tests/` | Tests pytest |
| `central.py`, `noeud.py`, `simulation.py` (racine) | Premier prototype local en mémoire, RS(4, 2), conservé |

---

## 2. Rappels théoriques

### GF(2^8)

Tous les calculs se font dans le **corps de Galois à 256 éléments** : un
élément = un octet, donc n'importe quel fichier se code octet par octet
sans jamais déborder de [0, 255].

- **Addition = XOR** (pas de retenue). Soustraire est la même chose qu'additionner.
- **Multiplication** : un octet est vu comme un polynôme à coefficients
  dans {0, 1}, et on multiplie modulo le polynôme primitif
  `x^8 + x^4 + x^3 + x^2 + 1` (0x11D). En pratique, on passe par des tables
  de logarithmes : `a × b = 2^(log a + log b)`.
- Tout élément non nul a un **inverse** : on peut donc résoudre des
  systèmes linéaires (Gauss-Jordan), exactement comme avec des réels.

### Reed-Solomon RS(k, m)

On multiplie le vecteur des k morceaux de données par une **matrice
génératrice** F de taille (k + m) × k. Si **toute** sous-matrice k × k de F
est inversible (code *MDS*), alors n'importe quels k morceaux survivants
suffisent : on garde leurs k lignes A', et `D = A'^-1 × C'`. RS(6, 4) tolère
donc **n'importe quelles 4 pannes**.

La matrice du tutoriel d'origine (Plank 1996) ne garantissait pas cette
propriété. On utilise la correction de **Plank & Ding (2003)** : on part
d'une matrice de Vandermonde `V[i][j] = i^j` (toute sous-matrice k × k est
inversible) puis on fait des opérations sur les **colonnes** pour que le haut
devienne l'identité, ce qui conserve l'inversibilité.

Défaut : pour réparer **un seul** morceau perdu, il faut en lire **6**.

### LRC(k, l, r) (Huang et al. 2012, Windows Azure Storage)

Les k données sont réparties en **l groupes** ; chaque groupe a une parité
**locale** (le XOR du groupe), et **r parités globales** couvrent tout :

```
P1 = D1 ⊕ D2 ⊕ D3                 P2 = D4 ⊕ D5 ⊕ D6
Q1 = a1·D1 + a2·D2 + a3·D3 + b1·D4 + b2·D5 + b3·D6          (dans GF(2^8))
Q2 = a1²·D1 + a2²·D2 + a3²·D3 + b1²·D4 + b2²·D5 + b3²·D6
```

- **1 panne dans un groupe** : XOR des 3 autres membres → **3 lectures au
  lieu de 6**, sans aucune multiplication.
- Sinon : on résout le système linéaire avec toutes les parités survivantes.
- **Coefficients** (Huang et al.) : a ∈ {0x10, 0x20, 0x30} (4 bits faibles
  nuls), b ∈ {0x01, 0x02, 0x03} (4 bits forts nuls). Une somme de `a` n'est
  jamais égale à une somme de `b`, ce qui rend inversibles tous les systèmes
  à 2 pannes par groupe. Résultat (vérifié sur les 1024 ensembles de pannes
  possibles) : **toute combinaison de r + 1 = 3 pannes** est récupérable, et
  180 des 210 combinaisons de 4 pannes (85,7 %). Le code est *maximalement
  récupérable* : aucun LRC(6, 2, 2) ne peut faire mieux.

### Code systématique

Dans les deux codes, les k premières lignes de la matrice génératrice sont
l'identité : **les morceaux D1..D6 sont les données brutes**, sans
transformation. Conséquences :

- une lecture sans panne ne coûte aucun calcul (on recolle D1..D6) ;
- en mode dégradé, **chaque morceau de données survivant est directement
  utilisable**, même quand on ne peut plus rien décoder. C'est ce qui rend
  le mode dégradé possible.

### Interface commune (`codage.py`)

`ReedSolomon` et `LRC` héritent de `Codage` ; le central, le benchmark et les
tests ne savent pas quel code ils utilisent.

| Méthode | Rôle |
|---------|------|
| `encoder(donnees)` | k morceaux → n morceaux codés |
| `decoder(morceaux)` | → `(données, nombre de morceaux lus)` ; lève `ErreurDecodage` si impossible |
| `decoder_partiel(morceaux)` | mode dégradé : `{index: données}` de tout ce qui est récupérable |
| `reconstruire_morceau(morceaux, i)` | → `(morceau i, nombre de morceaux lus)` |
| `plan_lecture(disponibles, voulus)` | quels morceaux lire **au minimum** |
| `nom`, `surcout()`, `tolerance()`, `parametres()` | `"rs"`/`"lrc"`, n/k, 4 ou 3, `{"k": 6, ...}` |
| `fabrique_codage("rs" / "lrc")` | RS(6, 4) ou LRC(6, 2, 2) |

---

## 3. Installation et lancement

Prérequis : **Docker** avec Docker Compose. Pour les tests, le benchmark et
`scenarios.py` (hors Docker) : **Python 3.10+**.

```bash
# Démarrer le central et les 10 nœuds
docker compose up --build -d
docker compose ps                 # 11 conteneurs "running"

# Ouvrir le site
#   http://localhost:8000              stockage, pannes, lecture
#   http://localhost:8000/comparaison  graphiques RS / LRC

docker compose logs -f central    # journal du central
docker compose down               # arrêter (les données restent dans les volumes)
docker compose down -v            # arrêter ET effacer tous les fichiers stockés
```

Pour travailler hors Docker :

```bash
pip install flask==3.0.3 requests pillow matplotlib pytest
python -m pytest                  # tous les tests
python benchmark.py               # benchmark complet (5 à 10 min)
python scenarios.py               # scénarios sur les vrais conteneurs (Docker lancé)
```

> Mise à jour depuis une ancienne version : les fichiers stockés avant
> l'arrivée des métadonnées par fichier (`/meta/metadonnees.json`) ne sont
> plus listés. `docker compose down -v` repart d'un stockage vide.

---

## 4. Utilisation du site et de l'API

### Le site, pas à pas (http://localhost:8000)

1. **Les nœuds** : une carte par nœud, **verte si vivant, rouge si en panne**,
   avec le morceau que le nœud porte pour chaque fichier (« D1 · photo.png »,
   en rouge s'il est absent du disque). Boutons **Mettre en panne** /
   **Relancer** (vrai `docker stop` / `docker start`) et **Vider le disque**.
2. **Stocker un fichier** : choisir l'algorithme (**Reed-Solomon** ou
   **LRC**), puis le fichier (5 Mo au plus), puis « Envoyer au central ».
3. **Fichiers stockés** : nom, algorithme, taille, type, paramètres,
   dimensions de l'image, état complet / incomplet. Le bouton
   **Métadonnées** déplie le JSON complet du fichier. **Supprimer** efface
   un fichier, **Tout supprimer** (en haut de la section) les efface tous.
   Comme c'est définitif, le premier clic fait passer le bouton au rouge
   (« Confirmer ? ») et seul un second clic dans les 4 secondes supprime.
4. **Lire** : le fichier est relu et affiché avec un badge **intact**,
   **dégradé** ou **perdu**, le pourcentage récupéré, les morceaux et les
   octets (ou lignes) perdus. Pour une **image dégradée**, l'original, la
   version **brute** (lignes perdues en noir) et la version **interpolée**
   sont affichés côte à côte.
5. **Réparer les morceaux manquants** : recrée les morceaux absents sur les
   nœuds vivants (réparation locale par XOR pour LRC quand c'est possible).
6. À droite, **chaque requête HTTP** envoyée aux nœuds s'affiche en direct.
7. La page **Comparaison** (lien en haut) trace avec Chart.js le surcoût,
   les lectures pour réparer une panne, les octets transférés, les temps,
   le taux de survie et le pourcentage moyen récupéré en mode dégradé.

### L'API

| Méthode et route | Rôle |
|------------------|------|
| `POST /fichier?algo=rs\|lrc` | envoie un fichier (champ de formulaire `fichier`, ou corps brut avec `&nom=...`) |
| `GET /fichier/<id>` | relit le fichier ; réponse JSON (statut, pourcentage, pertes, liens) |
| `GET /telecharger/<id>/<version>` | `fichier`, `brute`, `interpolee` ou `original` (`?telecharger=1` pour forcer le téléchargement) |
| `GET /fichiers` | liste des fichiers (résumé des métadonnées) |
| `GET /metadonnees/<id>` | métadonnées complètes |
| `DELETE /fichier/<id>` | supprime un fichier : métadonnées, puis ses 10 morceaux |
| `DELETE /fichiers` | supprime **tous** les fichiers (les métriques sont gardées) |
| `GET /etat` | nœuds vivants et morceau de chaque fichier sur chaque nœud |
| `POST /noeud/<n>/panne` | `docker stop noeud<n>` |
| `POST /noeud/<n>/relancer` | `docker start noeud<n>` |
| `POST /noeud/<n>/vider` | efface le disque du nœud |
| `POST /reparer` | recrée les morceaux manquants |
| `GET /metriques` | mesures par algorithme + valeurs théoriques exactes |
| `DELETE /metriques` | remet les mesures à zéro |

```bash
# Envoyer une image en LRC (l'identifiant est dans la réponse)
curl -F "fichier=@photo.png" "localhost:8000/fichier?algo=lrc"
# {"id": "3d59200d9f20", "complet": true, "decoupage": "lignes_entrelacees", ...}

# Ou un fichier quelconque, en corps brut, en RS
curl --data-binary @rapport.pdf "localhost:8000/fichier?algo=rs&nom=rapport.pdf"

curl localhost:8000/metadonnees/3d59200d9f20
curl localhost:8000/fichier/3d59200d9f20
# {"statut": "intact", "pourcentage_recupere": 100.0, "morceaux_perdus": [],
#  "liens": {"fichier": "/telecharger/3d59200d9f20/fichier", ...}, "morceaux_lus": 6, ...}
curl -o relue.png localhost:8000/telecharger/3d59200d9f20/fichier

curl -X POST localhost:8000/noeud/2/panne
curl -X POST localhost:8000/noeud/2/relancer
curl -X POST localhost:8000/reparer
curl localhost:8000/metriques

curl -X DELETE localhost:8000/fichier/3d59200d9f20   # un fichier
curl -X DELETE localhost:8000/fichiers               # tous les fichiers
```

---

## 5. Métadonnées

Pour chaque fichier, le central écrit `/meta/<id>.json` (volume
`meta_central`) **avant d'envoyer le moindre morceau**, avec
`"complet": false`. Si le central s'arrêtait en plein envoi, on saurait
toujours quels morceaux existent et comment les relire. Le fichier ne passe
à `"complet": true` qu'une fois **tous** les morceaux confirmés par leur
nœud (après une réparation si un nœud était en panne à l'écriture). Le JSON
est écrit dans un fichier temporaire puis renommé : jamais à moitié écrit.

Exemple réel (hashs raccourcis) :

```json
{
  "id": "3d59200d9f20",
  "nom": "photo.png",
  "taille": 1802,
  "sha256": "c13a…",
  "type_mime": "image/png",
  "algorithme": "lrc",
  "parametres": {"k": 6, "l": 2, "r": 2},
  "decoupage": "lignes_entrelacees",
  "taille_donnees": 115200,
  "sha256_donnees": "c519…",
  "taille_morceau": 19440,
  "padding": 1440,
  "image": {"format": "PNG", "largeur": 240, "hauteur": 160,
            "mode": "RGB", "octets_par_ligne": 720},
  "morceaux": [
    {"index": 0, "nom": "D1", "noeud": "noeud1", "sha256": "bd49…", "confirme": true},
    {"index": 6, "nom": "P1", "noeud": "noeud7", "sha256": "e285…", "confirme": true},
    "…"
  ],
  "date_ecriture": "2026-11-28T13:13:18",
  "complet": true
}
```

| Champ | Signification |
|-------|---------------|
| `taille`, `sha256` | taille et hash du fichier envoyé |
| `type_mime` | détecté par Pillow pour une image, sinon envoyé par le navigateur ou deviné par l'extension |
| `algorithme`, `parametres` | `rs` avec `k, m` ou `lrc` avec `k, l, r` : le code est recréé à l'identique à la lecture |
| `decoupage` | `contigu` (fichier ordinaire) ou `lignes_entrelacees` (image) |
| `taille_donnees`, `sha256_donnees` | ce qui a vraiment été découpé : les pixels bruts pour une image, le fichier sinon |
| `taille_morceau`, `padding` | taille d'un morceau et zéros ajoutés pour que les 6 morceaux soient égaux |
| `image` | format d'origine, largeur, hauteur, mode (RGB, L, RGBA…), octets par ligne |
| `morceaux` | **placement** (morceau → nœud), hash de chaque morceau, confirmation |

Le hash de chaque morceau sert à chaque lecture : un morceau corrompu sur
un disque est **ignoré** comme s'il était perdu, au lieu de fausser tout le
décodage (testé dans `test_morceau_corrompu_ignore_grace_au_hash`).

### Pourquoi stocker les pixels bruts d'une image ?

Un PNG ou un JPEG est **compressé** : un seul octet perdu au milieu du flux
rend souvent toute la suite de l'image illisible. Le central envoie donc
les **pixels bruts** (`Image.tobytes()`), découpés en **lignes entrelacées** :
le morceau i contient les lignes i, i + 6, i + 12… Une panne n'efface pas
un sixième de l'image d'un bloc, mais **une ligne sur six**, réparties sur
toute la hauteur : chaque ligne perdue a des voisines intactes.

---

## 6. Mode dégradé

### Pourquoi on ne peut pas tout récupérer au-delà de la tolérance

Retrouver 6 morceaux de données inconnus demande **6 équations
indépendantes**, c'est-à-dire 6 morceaux survivants dont les lignes de la
matrice génératrice sont indépendantes. Avec 5 pannes sur 10, il ne reste
que 5 morceaux : 5 équations pour 6 inconnues, le système a une infinité de
solutions. Ce n'est pas une faiblesse de l'implémentation : **aucun** code
à 10 morceaux pour 6 données ne peut faire mieux (borne de Singleton).

### Ce qu'on récupère quand même

`GET /fichier/<id>` ne plante jamais :

1. **Lecture normale** : le central télécharge le plan de lecture, décode,
   vérifie les hashs → statut **`intact`**.
2. Si c'est impossible, **mode dégradé** : le central télécharge tout ce qui
   reste et `decoder_partiel` récupère :
   - les **morceaux de données survivants** (code systématique : rien à calculer) ;
   - pour LRC, les morceaux **réparables localement** (seul perdu de son groupe : XOR) ;
   - les **sous-systèmes résolubles** : Gauss-Jordan sur [lignes disponibles | I] ;
     la donnée j est récupérable exactement quand une ligne réduite vaut
     `e_j` (fonction `combinaisons_unitaires` de `matrice.py`, vérifiée
     contre un calcul de rang sur toutes les combinaisons de pannes).
3. Chaque morceau récupéré est **vérifié avec son hash** ; les morceaux
   perdus sont **remplacés par des zéros**.
4. Statut **`degrade`** s'il reste au moins un octet utile, **`perdu`**
   seulement si **aucun morceau de données** n'a pu être retrouvé.

Exemple : LRC avec D1, D2, D4, Q1 et Q2 perdus (5 pannes). D4 est le seul
perdu de son groupe, donc `D4 = D5 ⊕ D6 ⊕ P2` ; D1 et D2 restent perdus (une
seule équation, P1, pour deux inconnues). Avec RS, dans le même cas, seules
les données survivantes sont utilisables (D3, D5, D6) : un code MDS ne peut
rien recalculer avec moins de k morceaux.

### Réponse JSON

```json
{
  "id": "3d59200d9f20", "nom": "photo.png", "algo": "lrc",
  "statut": "degrade",
  "pourcentage_recupere": 66.2,
  "morceaux_perdus": ["D1", "D2"],
  "lignes_perdues": [[0, 2], [6, 8], "…"], "nb_lignes_perdues": 54,
  "liens": {"fichier": "/telecharger/3d59200d9f20/fichier",
            "brute": "/telecharger/3d59200d9f20/brute",
            "interpolee": "/telecharger/3d59200d9f20/interpolee",
            "original": "/telecharger/3d59200d9f20/original"},
  "morceaux_lus": 5, "octets_transferes": 97200, "temps_decodage_ms": 48.2,
  "noeuds_morts": ["noeud1", "noeud2", "noeud4", "noeud9", "noeud10"]
}
```

- **Fichier texte ou binaire** : le fichier rendu a des **zéros** aux
  endroits perdus, et `plages_perdues` liste les plages d'octets
  `[début, fin[` (ex. `[[171, 513]]`). Le site affiche les octets perdus
  d'un texte avec le caractère ▒.
- **Image** : reconstruite avec `Image.frombytes(mode, (largeur, hauteur))`
  grâce aux métadonnées, en deux versions PNG (sans perte) :
  - **brute** : lignes perdues en noir ;
  - **interpolée** : chaque ligne perdue = moyenne de la ligne connue la plus
    proche au-dessus et en dessous (copie de la voisine au bord de l'image).
  `original` est une copie réduite (512 px au plus) gardée dans
  `/meta/references/` **uniquement pour l'affichage côte à côte** : elle ne
  sert jamais au décodage.

![Original, brute, interpolée](exemple_degrade.png)

*Image test, LRC, 5 pannes (D1, D2, D4, Q1, Q2) : original, version brute,
version interpolée. D4 a été réparé par XOR ; D1 et D2 (1 ligne sur 3) sont
interpolés.*

---

## 7. Scénario de démonstration

Sur le site (ou avec curl, voir section 4) :

1. **Upload** : choisir **LRC**, envoyer une image (par ex. `image_test.png`,
   générée par le benchmark). La liste indique « complet · image PNG ». Les
   métadonnées montrent `"decoupage": "lignes_entrelacees"`.
2. **2 pannes → intact** : mettre en panne `noeud2` et `noeud9`, puis
   « Lire ». Badge **intact**, 100 %. Le journal montre 6 lectures : D2 est
   recalculé par XOR de D1, D3, P1.
3. **5 pannes → dégradé** : mettre aussi en panne `noeud1`, `noeud4` et
   `noeud10`. « Lire » : badge **dégradé**, environ **66 %** récupéré, D1 et D2
   perdus, D4 réparé localement. Les trois images apparaissent côte à côte :
   lignes noires dans la version brute, image presque intacte dans la version
   interpolée (PSNR ≈ 9 dB → ≈ 33 dB). Avec un fichier RS, la même panne ne
   laisse que D3, D5 et D6 (50 %).
4. **Réparation** : relancer les 5 nœuds, « Vider le disque » de `noeud2`,
   puis « Réparer les morceaux manquants ». Le journal montre que LRC ne lit
   que **3 morceaux** (`noeud1`, `noeud3`, `noeud7`) ; un fichier RS en lit 6.
   Relire : **intact**.
5. Ouvrir **Comparaison** pour voir les métriques de toutes ces opérations.

`scenarios.py` automatise un scénario équivalent sur les vrais conteneurs
(écriture, 1 et 4 pannes, 5 pannes en mode dégradé, réparation, 50 essais
aléatoires).

---

## 8. Benchmark et tests

### Tests (pytest)

```bash
python -m pytest          # 112 tests (+ 5553 sous-tests), environ 10 s
```

| Fichier | Ce qui est vérifié |
|---------|--------------------|
| `test_reed_solomon.py` | GF(2^8), matrices, RS, prototype local |
| `test_lrc.py` | structure LRC, coefficients de Huang, maximalement récupérable (1024 cas), réparation locale |
| `test_codage.py` | encodage / décodage pour **toutes** les combinaisons de pannes tolérées, codes systématiques, `tolerance()`, décodage partiel comparé à un calcul de rang |
| `test_decoupage.py` | découpages contigu et entrelacé (aller-retour), plages perdues, fonctions du benchmark |
| `test_metadonnees.py` | métadonnées écrites **avant** le premier envoi (nœuds simulés), contenu, placement, image en pixels bruts entrelacés, `complet` |
| `test_mode_degrade.py` | avec m + 1 pannes et plus : pas `perdu` tant qu'une donnée survit, octets survivants exacts ; images (RGB, L, RGBA) : dimensions et mode ; scénarios de bout en bout ; morceau corrompu |
| `test_api.py` | `/etat`, pannes, réparation (6 lectures RS, 3 LRC), réparation locale au-delà de la tolérance, métriques, suppression (un fichier, tous, nœud injoignable) |
| `test_noeud.py` | le nœud de stockage : stocker, lire, supprimer un morceau |
| `test_metriques.py` | enregistrement et résumé des métriques |

Les tests du central n'utilisent ni Docker ni le réseau : `tests/conftest.py`
remplace le module `requests` du central par 10 **nœuds simulés** en
mémoire, que l'on peut « tuer ».

### Benchmark

```bash
python benchmark.py             # complet (5 à 10 min selon la machine)
python benchmark.py --rapide    # sans le fichier de 10 Mo (environ 40 s)
```

1. Valeurs exactes (toutes les combinaisons de pannes).
2. Fichiers de **1 Ko, 1 Mo et 10 Mo** : temps d'encodage, de décodage
   (D1 perdu), de réparation, morceaux et octets lus.
3. **Monte Carlo** : 1000 essais pour chaque nombre de pannes de **1 à 8**
   (mêmes pannes et mêmes données pour les deux codes) : taux de
   récupération complète et pourcentage moyen récupéré. Chaque octet
   récupéré est comparé à l'original.
4. **Image test** (`image_test.png`, 192 × 128) : PSNR entre l'original et
   l'image reconstruite (brute et interpolée), moyenne sur les essais non
   intacts.

Sorties : `resultats.csv` (une ligne par valeur), `benchmark_temps.png`,
`benchmark_reparation.png`, `benchmark_survie.png`, `benchmark_degrade.png`,
`benchmark_psnr.png`, `exemple_degrade.png`.

---

## 9. Résultats et discussion RS / LRC

Python pur, PC portable : les temps varient d'une machine à l'autre, les
rapports entre RS et LRC beaucoup moins. Monte Carlo : 1000 essais par
colonne ; les valeurs exactes sont entre parenthèses.

### Coût et réparation

| Mesure | RS(6, 4) | LRC(6, 2, 2) |
|---|---:|---:|
| Surcoût de stockage | ×1,67 | ×1,67 |
| Pannes tolérées quelles qu'elles soient | **4** | 3 |
| Lectures pour réparer 1 panne (moyenne sur les 10 morceaux) | 6,0 | **3,6** |
| Lectures pour réparer D1 | 6 | **3** |
| Octets lus pour réparer D1 (fichier de 10 Mo) | 10,0 Mo | **5,0 Mo** |
| Encodage 1 Ko / 1 Mo / 10 Mo | 2 ms / 4,4 s / 52,7 s | 2 ms / 5,0 s / 50,1 s |
| Décodage avec D1 perdu, 1 Mo / 10 Mo | 3,6 s / 32,1 s | **0,12 s / 0,95 s** |
| Réparation de D1, 1 Mo / 10 Mo | 3,4 s / 21,0 s | **0,10 s / 0,90 s** |

Les temps absolus varient beaucoup d'une exécution à l'autre sur la même
machine (de 23 s à 53 s pour encoder 10 Mo) ; les rapports entre les deux
codes, eux, restent stables : encodage équivalent, décodage et réparation
d'une donnée **plus de 20 fois plus rapides** avec LRC.

### Pannes : Monte Carlo (1000 essais par ligne)

| Pannes | Récupération complète RS | Récupération complète LRC | % récupéré RS | % récupéré LRC | PSNR image RS (brute → interpolée) | PSNR image LRC (brute → interpolée) |
|---:|---:|---:|---:|---:|---:|---:|
| 1 | 100 % (100 %) | 100 % (100 %) | 100 % | 100 % | intacte | intacte |
| 2 | 100 % (100 %) | 100 % (100 %) | 100 % | 100 % | intacte | intacte |
| 3 | 100 % (100 %) | 100 % (100 %) | 100 % | 100 % | intacte | intacte |
| 4 | **100 % (100 %)** | 84,7 % (85,7 %) | **100 %** | 95,0 % | intacte | 9,7 → 32,8 dB |
| 5 | 0 % (0 %) | 0 % (0 %) | 49,9 % (50,0 %) | **56,0 %** (56,0 %) | 7,9 → 30,5 dB | 8,5 → 31,3 dB |
| 6 | 0 % | 0 % | 39,8 % (40,0 %) | **42,7 %** (42,9 %) | 7,0 → 28,8 dB | 7,2 → 29,1 dB |
| 7 | 0 % | 0 % | 30,9 % (30,0 %) | **31,8 %** (30,8 %) | 6,3 → 26,7 dB | 6,4 → 26,8 dB |
| 8 | 0 % | 0 % | 19,3 % (20,0 %) | 19,3 % (20,0 %) | 5,6 → 22,9 dB | 5,6 → 22,9 dB |

Le PSNR est la moyenne sur les essais où l'image n'est pas intacte (un
PSNR infini n'a pas de moyenne). Au-delà de 30 dB, la différence avec
l'original est difficile à voir.

![Temps de calcul](benchmark_temps.png)
![Coût de réparation](benchmark_reparation.png)
![Récupération complète](benchmark_survie.png)
![Pourcentage récupéré](benchmark_degrade.png)
![PSNR](benchmark_psnr.png)

### Discussion

**Stockage : égalité.** 10 morceaux pour 6 de données dans les deux cas
(×1,67). À budget disque égal, on échange de la tolérance contre une
réparation bon marché.

**Tolérance garantie : avantage RS.** RS(6, 4) est MDS : *n'importe quelles*
4 pannes. LRC(6, 2, 2) n'en garantit que 3 et récupère 85,7 % des cas à 4
pannes : 2 de ses 4 parités ne « voient » qu'un groupe. À 5 pannes, aucun
des deux ne peut tout relire.

**Réparation d'une panne : avantage LRC, et c'est le cas le plus
fréquent.** Pour 8 morceaux sur 10, LRC lit 3 morceaux au lieu de 6 :
**deux fois moins de trafic réseau** pour réparer D1. En moyenne sur les 10
morceaux : 3,6 lectures contre 6 (**−40 %**). Le décodage avec une donnée
perdue est aussi bien plus rapide (un XOR au lieu d'une inversion de
matrice suivie de 36 multiplications par octet).

**Au-delà de la tolérance : léger avantage LRC.** Grâce aux groupes, LRC
répare souvent un groupe par XOR même quand le fichier entier est perdu
pour le décodage complet : avec 5 pannes, il récupère en moyenne **56 %**
des données contre **50 %** pour RS (un code MDS ne peut rien recalculer
avec moins de k morceaux : il ne garde que les données survivantes). L'écart
se réduit quand les pannes augmentent, et disparaît à 8 pannes. Pour les
images, l'interpolation fait passer le PSNR d'environ 8 dB (lignes noires)
à environ 30 dB à 5 pannes : l'image reste **parfaitement reconnaissable**
alors qu'un PNG avec 5 octets perdus serait souvent illisible.

**Lecture sans panne et encodage : égalité.** Les deux codes sont
systématiques (lecture = recoller D1..D6) et passent par la même boucle
« matrice × octets » à l'encodage.

### Conclusion : quand choisir l'un ou l'autre ?

- **Reed-Solomon** quand la priorité est la **tolérance maximale** pour un
  surcoût donné, et que les réparations sont rares : archivage, données
  froides, petits systèmes où le réseau n'est pas le goulot d'étranglement.
- **LRC** quand les **pannes simples sont fréquentes** et que le **réseau
  est la ressource limitante** (grands centres de données) : la réparation
  coûte deux fois moins, et le mode dégradé récupère un peu plus. C'est le
  choix d'Azure. Pour retrouver la tolérance de RS, il faudrait une parité
  globale de plus : LRC(6, 2, 3), 11 nœuds, ×1,83.

---

## 10. Limites et améliorations possibles

- **Vitesse** : calcul octet par octet en Python pur (≈ 2 s par Mo à
  l'encodage), d'où la limite de 5 Mo par fichier et de 4 Mo de pixels bruts
  par image. Amélioration : multiplier des morceaux entiers avec
  `bytes.translate` (une table de 256 octets par coefficient) et des XOR sur
  de grands entiers, ou numpy : facilement 100 fois plus rapide.
- **Images** : l'image rendue est toujours en PNG (sans perte) ; un JPEG relu
  n'a donc pas les mêmes octets que le fichier envoyé, mais les mêmes
  pixels (c'est le hash des pixels qui est vérifié). Un GIF animé ne garde
  que sa première image ; une image à palette est convertie en RGB(A).
  L'interpolation est volontairement simple (moyenne de deux lignes) : une
  interpolation qui suit les contours ferait mieux.
- **Copie de référence** : la version « original » affichée côte à côte est
  une vignette gardée sur le central, ce qu'un vrai système ne ferait pas.
- **Un seul central** : c'est un point unique de panne, et les métadonnées
  ne sont pas répliquées. Amélioration : répliquer `/meta` (3 copies) ou
  utiliser un consensus (Raft).
- **Placement fixe** : le morceau i est toujours sur `noeud(i+1)` ; un vrai
  système répartirait les morceaux (hachage cohérent) et éviterait de
  mettre deux morceaux d'un même groupe LRC dans la même baie.
- **Latence avec un nœud arrêté** : mesurée par `scenarios.py`, une lecture
  prend environ 0,2 s sans panne mais environ 4 s dès qu'un nœud est arrêté,
  quel que soit leur nombre (les requêtes partent en parallèle). Le délai
  d'une seconde de `requests` ne couvre probablement pas la résolution DNS
  du nom d'un conteneur arrêté. Amélioration : garder en cache la liste des
  nœuds vivants, ou viser les nœuds par adresse IP.
- **Suppression et nœuds en panne** : un nœud injoignable au moment d'une
  suppression garde son morceau (signalé dans la réponse et sur le site).
  Ce morceau orphelin est inoffensif (plus aucune métadonnée ne le cite),
  mais il occupe de la place ; `/reparer` pourrait les nettoyer.
- **Réparation manuelle** : `/reparer` est déclenchée à la main et ne
  recrée les morceaux que sur les nœuds vivants.
- **Métriques** : `metriques.json` est réécrit en entier à chaque opération
  (très bien pour une démo, pas pour des millions d'opérations).
- **Sécurité** : le socket Docker monté dans le central lui donne un contrôle
  total sur Docker ; acceptable pour une simulation sur sa propre machine
  uniquement. Aucune authentification sur l'API.

---

## 11. Références

- J. S. Plank, *A Tutorial on Reed-Solomon Coding for Fault-Tolerance in
  RAID-like Systems*, Technical Report CS-96-332, University of Tennessee, 1996.
- J. S. Plank, Y. Ding, *Note: Correction to the 1997 Tutorial on
  Reed-Solomon Coding*, Technical Report CS-03-504, University of
  Tennessee, 2003 (publié dans *Software: Practice and Experience*, 2005).
- C. Huang, H. Simitci, Y. Xu, A. Ogus, B. Calder, P. Gopalan, J. Li,
  S. Yekhanin, *Erasure Coding in Windows Azure Storage*, USENIX Annual
  Technical Conference (ATC), 2012.
