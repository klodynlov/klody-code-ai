# Blender MCP pour Klody

Installation locale vérifiée le 10 septembre 2026 : Blender 5.1.2 ; Blender Lab MCP v1.0.0 ; SDK MCP 1.30.0 ; 17 outils conservés dans `tools.json`.

```
Klody API → http://127.0.0.1:8095/mcp → 127.0.0.1:9876 → Blender ouvert
```

La source est le dépôt officiel https://projects.blender.org/lab/blender_mcp, tag v1.0.0, commit `03004fd0216bfe5e0a3d9ac9b47d5efadc3d78c4`. Le nom du package est `blender-mcp`, mais l’installation utilise cette source officielle et non un package homonyme choisi au hasard sur PyPI. Les empreintes sont enregistrées dans `installation.json`. Le code amont est GPL-3.0-or-later ; les notices figurent dans chaque fichier de l’extension.

L’extension installée se nomme **Klody MCP (Blender Lab)**, module `bl_ext.user_default.klody_blender_mcp`, dans le dépôt local User Default de Blender 5.1. Le patch `local-loopback.patch` permet les communications locales même lorsque l’accès Internet de Blender est désactivé, mais refuse un hôte autre que `127.0.0.1`. Cet accès Internet global est resté désactivé. Les réglages de l’extension sont sauvegardés avec son démarrage automatique.

Le serveur HTTP conserve la protection contre DNS rebinding du SDK. Il utilise un environnement dédié `~/.klody/venvs/blender-mcp`, hors du dépôt scanné par Klody. `requirements.lock` fixe les dépendances ; MCP 2.x est incompatible avec l’API FastMCP employée par cette version amont. Le script `scripts/start-blender-mcp.sh` est lancé par `~/Library/LaunchAgents/com.klody.blender-mcp.plist`, chargé dans la session utilisateur. Log : `~/Library/Logs/klody-blender-mcp.log`.

La clé `blender` a été ajoutée au JSON `KLODY_MCP_SERVERS` du `.env` existant. Les 11 autres entrées sont conservées ; une sauvegarde locale protégée de ce fichier a été faite avant modification. L’API Klody inactive a été relancée pour lire la configuration.

## Vérification et utilisation

Le client réel `tools.mcp_bridge.MCPManager` de Klody découvre les 17 outils. Il a lu la scène, déplacé temporairement le cube de 0,25 m, puis restauré position, sélection, frame et interface. Le déplacement et le retour ont été contrôlés visuellement. Les preuves sont dans `LibraryBrainSkills/reports/blender/mcp-*.json`.

Commencer par `mcp__blender__get_objects_summary`. Utiliser `mcp__blender__execute_blender_code` pour la tâche demandée en affectant un dictionnaire à `result`. Ce tool dispose de l’environnement Python de Blender ; ce n’est pas un mécanisme de confinement du code. Le skill `librarybrain_blender` décrit inspection, modification ciblée et relecture. Le script de diagnostic `inspect_scene.py` reste disponible pour les fichiers hors interface.

Les appels locaux expirent après 45 s ; Klody après 60 s. Une expiration ne signifie pas que le travail exécuté a été annulé. Inspecter avant de relancer une mutation. Les outils CLI amont et les captures renvoyant de volumineux blocs d’image sont écartés de cette surface ; les outils de rendu vers un chemin local sont disponibles.

Si Blender est fermé, la découverte HTTP peut réussir mais les outils de scène échouent explicitement. Ouvrir Blender et vérifier l’extension dans les préférences. Ne pas changer globalement ses permissions Internet ni réinitialiser la scène pour réparer la connexion.

Pour reproduire l’installation Python : créer l’environnement dédié avec Python 3.11, puis installer ce `requirements.lock` avec uv. Pour l’extension, installer `klody-blender-mcp-1.0.0.zip` depuis le disque. Les chemins du plist et des scripts doivent être adaptés sur un autre poste. L’archive amont non modifiée est aussi conservée séparément.

## Import des bibliothèques d’assets — 13 septembre 2026

Deux outils locaux complètent les 17 outils amont (19 au total) :
`list_asset_library_assets` puis `import_asset_collection`. Ils résolvent le chemin
via les préférences Blender, listent les collections marquées comme assets et
importent uniquement la collection choisie. Le code utilise l’API de données Blender,
sans changer d’éditeur, ouvrir un autre fichier ni sauvegarder la scène actuelle.
`scene_name` cible une scène existante ; les répétitions réutilisent l’import par défaut.

Implémentation : `asset_library_tools.py` (MCP) et `asset_library_runtime.py` (bpy).
Validation : unittest `test_asset_tools.py` dans le venv Blender MCP ;
`Blender --background --factory-startup --disable-autoexec --python-exit-code 1 --python integrations/blender/verify_asset_runtime.py`.
Ce dernier test crée ses propres assets temporaires : il ne touche pas à Blender ouvert.

Les mots Z-Anatomy et Human Generator chargent désormais le serveur Blender même
sans le mot « Blender ». Une consigne ciblée rappelle à brain/coder que les assets
s’importent par script. Après mise à jour, relancer le service blender-mcp et
l’API Klody inactive pour vider son cache de découverte MCP.

## Blender fermé : ouverture automatique — 13 décembre 2026

`lancement.py` enveloppe `send_code`, passage obligé de tous les outils : connexion
refusée sur :9876 ⇒ `open -a Blender`, attente de l'extension (30 s au plus), appel
rejoué une fois, avec `klody_note` (« scène de démarrage »). Seul un REFUS est rejoué ;
un délai dépassé jamais (le code tourne peut-être encore). Outil explicite :
`launch_blender` (21 outils au total depuis la section suivante). Le paragraphe « Si Blender est fermé… Ouvrir
Blender » plus haut ne vaut plus que pour deux cas, nommés par le serveur :
extension arrêtée dans un Blender ouvert (jamais relancé : travail non sauvegardé),
et fenêtre macOS de première ouverture (« app téléchargée d'Internet »), que seul
l'utilisateur peut accepter. Tests : `tests/test_blender_lancement.py`.
Déploiement : relancer `com.klody.blender-mcp` puis `com.klody.api`.

## Personnage humain et aperçu vérifié — 13 décembre 2026

Même demande, étape suivante : Blender ouvert seul, le modèle a écrit son propre
script (15 primitives fusionnées, caméra posée sans orientation, cube de
démarrage laissé au milieu), a rendu une image **entièrement grise**, puis a
annoncé « voici l'homme 3D ». L'outil amont `render_thumbnail_to_path` avait
rendu `ok` sur cette image : il ne mesure rien.

- `create_human_figure` construit en un appel un personnage articulé de 16
  pièces (tête avec visage et cheveux, cou, torse, bassin, bras, avant-bras,
  mains, cuisses, jambes, pieds), `homme` ou `femme`, à la taille demandée.
  Chaque pièce pivote autour de son articulation. Il retire le cube du fichier
  de démarrage (fichier jamais enregistré, cube intact, lui seul), cadre la vue
  3D, puis rend et juge l'aperçu. Un `name` déjà créé est réutilisé : un appel
  rejoué après un délai dépassé ne duplique rien.
- `render_preview` remplace `render_thumbnail_to_path`. Caméra et éclairage
  temporaires placés face aux objets, scène rétablie ensuite ; rendu sur fond
  transparent, part de l'image couverte par les objets renvoyée dans
  `couverture_pct`. Sous 0,5 % : `status: "vide"` et « IMAGE VIDE », jamais un
  succès. `use_scene_camera=true` juge la caméra de la scène telle qu'elle est.

Contrôle en vrai Blender (17 vérifications, dont la caméra de l'incident ⇒
`vide`) :

```bash
/Applications/Blender.app/Contents/MacOS/Blender --background --factory-startup --python integrations/blender/verify_personnage_runtime.py
```

`tests/test_blender_personnage.py` couvre ce qui se vérifie sans Blender. Il a
nommé le bug sur lequel le premier essai réel échouait : `locals()` dans un outil défini en
fermeture embarque `send_code` lui-même (« Object of type function is not JSON
serializable »).

Deux défauts vus seulement en REGARDANT les images, pas dans les statuts : un
décor laissé dans la scène remplissait l'aperçu à la place du personnage
(`couverture_pct` 60 % ; les objets non nommés sont désormais écartés du rendu),
et dans la fenêtre de Blender le personnage restait minuscule en haut de
l'écran (`select_set` levait sur des objets tout juste liés, un `except` muet
l'avalait ; la vue est réglée par ses attributs, `vues_3d_cadrees` le compte).

### Corps sculpté (style par défaut) — même jour

Retour de l'utilisateur sur le mannequin articulé, image de référence à l'appui :
il voulait un corps modelé d'une seule pièce, teinte argile. La bibliothèque
Z-Anatomy déjà installée porte la surface du corps d'un homme en 240 plaques
(« Pectoral region.l », « Palm.r »…). `create_human_figure(style='sculpte')`,
désormais le défaut, les charge par leur nom (liste `_PLAQUES`, relevée dans la
collection « Regions of human body » ; les `.j`/`.g` sont des étiquettes), les
soude, comble les ouvertures (orbites, narines), met à l'échelle et lisse :
un maillage d'environ 22 000 sommets, construit en 0,5 s.

- Sans `full_anatomy`, la plaque urogénitale est écartée et comblée : mannequin
  neutre.
- `gender='femme'` ou bibliothèque absente ⇒ mannequin articulé, et le champ
  `repli` du résultat dit pourquoi. Jamais un repli muet.
- Tout ce que le chargement amène (plaques, parents, matériaux) est retiré :
  restent un objet, un maillage, un matériau.
- Z-Anatomy est sous licence CC BY-SA 4.0 : le résultat de l'outil nomme la
  source ; un rendu diffusé doit la citer.

Vu en regardant le DOS du premier assemblage : une zone plate à la place des
omoplates. Les plaques du dos sont rangées hors des sous-collections retenues ;
le comblement des trous masquait leur absence de face. Contrôle : 27
vérifications en vrai Blender (corps fermé, hauteur, nettoyage, replis nommés).
Tour réel depuis Blender fermé : un appel, 20,6 s.

## Corps modulable MPFB — 13 décembre 2026

Demandé par l'utilisateur après le corps sculpté : Z-Anatomy ne donne qu'un
homme adulte, sans squelette. MPFB (MakeHuman pour Blender, GPL, maillage de
base CC0) est installé comme extension :

```bash
/Applications/Blender.app/Contents/MacOS/Blender --online-mode --command extension install --sync --enable mpfb
```

`create_human_figure(style='modulable')` crée un corps d'homme ou de femme,
teinte argile, réglé par `age_years` (1-90), `muscle` et `weight` (0-1) ;
`rig=true` ajoute le squelette « default » (163 os) pour le poser. La taille
dépend de la morphologie : le corps est mesuré puis refait à l'échelle.

- **Ordre des styles** : `sculpte` → `modulable` → `articule`. Un style
  indisponible passe au suivant et le champ `repli` dit pourquoi. `gender='femme'`
  sans style précisé arrive donc sur MPFB, plus sur le mannequin géométrique.
- **Extension installée pendant que Blender tourne** : le runtime l'active à
  chaud (`addon_enable`) avant de renoncer. Vérifié sur un Blender ouvert avant
  l'installation.
- **Non installé** : les packs d'assets MakeHuman (peaux, cheveux, vêtements).
  Le corps est nu, neutre, sans cheveux ; c'est le rendu argile qui est visé.
- La boîte englobante du cadrage suit désormais les objets ÉVALUÉS : le
  maillage MPFB porte des aides masquées par un modificateur, qui élargissaient
  le cadre.

Contrôle en vrai Blender (à cette date) : 37 vérifications (femme, taille, corpulence mesurée
au tour de taille, squelette, rejeu sans doublon, remplacement).

Tour réel (Blender fermé, « crée moi une femme sportive de 1m70 en 3D, avec un
squelette pour la poser ») : `create_human_figure(gender='femme', height_m=1.7,
muscle=0.85, rig=true, style='modulable', weight=0.3)` dès le premier appel.
Vu en regardant : l'objet s'appelait « Homme » (nom par défaut fixe ; il suit
désormais `gender`), et la vue 3D se centrait sur les pieds dès qu'il y avait un
squelette (boîte englobante lue avant mise à jour de la couche de vue).

## Peaux, cheveux, vêtements — 13 décembre 2026

Demandé par l'utilisateur une fois le corps modulable en place. Huit packs
officiels MakeHuman (tous CC0, 837 Mo) sont extraits dans le dossier de données
de MPFB (`…/Blender/5.1/extensions/.user/blender_org/mpfb/data`) :
`makehuman_system_assets`, `skins01`, `hair01`, `shirts01`, `pants01`,
`dress01`, `underwear01`, `shoes01`, depuis
`https://files.makehumancommunity.org/asset_packs/<pack>/<pack>_cc0.zip`.
46 peaux, 35 coiffures, 89 vêtements.

- `create_human_figure(dressed=true)` : peau, yeux, sourcils, cils, cheveux,
  tenue et chaussures par défaut selon le genre. `skin`, `hair`, `clothes`
  choisissent ; `list_human_assets` donne les noms.
- Une tenue demandée sans style passe en `modulable` : le corps sculpté n'en a
  pas, et `repli` le dit.
- **Les noms sont résolus AVANT de créer le corps** : un nom faux lève une
  erreur qui cite les noms proches et ne laisse aucun objet dans la scène.
- **Nom partiel** : le début du nom gagne sur le simple « contient ». Vécu au
  premier essai : `male_elegantsuit` jugé ambigu, parce que contenu dans
  `female_elegantsuit01`.
- La tenue est posée APRÈS le squelette : chaque pièce s'y rattache.
- Packs absents : `dressed=true` retombe sur le mannequin `articule` (qui est
  habillé), nommé dans `repli`.

- `outfit` nomme la tenue complète en clair : `costume`, `decontracte`,
  `sport`, `travail`.

Quatre défauts trouvés en rejouant de vraies demandes (« un homme d'affaires
noir d'une cinquantaine d'années en costume ») et en regardant les images :

| vu | cause | remède |
|---|---|---|
| « en costume » ⇒ sweat et jean | `dressed=true` sans vêtement choisi | argument `outfit` |
| rappelé avec une autre tenue : ancien personnage rendu, `ok` | un `name` existant était réutilisé quoi qu'on demande | demande différente ⇒ reconstruit (`reconstruit: true`) ; identique ⇒ réutilisé |
| fenêtre Blender grise | ombrage « solide » sans textures | vue passée en aperçu des matériaux quand il y a une tenue |
| 20 appels, caméra déplacée, personnage agrandi ×2, aperçu écrasé | le modèle lisait `couverture_pct: 18` comme « trop petit » | le résultat dit `cadrage` correct (une silhouette debout couvre 10 à 25 %) ; un rendu par la caméra de la scène écrit un AUTRE fichier |

Un nouveau personnage demandé sur un emplacement occupé est posé à côté
(`decale`), vu aussi à l'image : deux demandes de suite se superposaient.

Contrôle en vrai Blender : 59 vérifications. Défaut connu, vu à l'image : le
jean de `female_casualsuit01` laisse voir la peau aux chevilles.

## L'aperçu s'affiche dans le chat de l'app — 13 décembre 2026

Rejoué par le WebSocket de l'app (`/api/ws`, validation comprise) : « crée moi un
homme en costume » réussit en 21 s, un seul appel — et le chat n'affichait que
`/var/folders/…/apercu_Homme.png`, un chemin que l'app ne sait pas ouvrir.

Deux pièces, côté API (`api/apercu_blender.py`), sans toucher à l'app :

- `GET /api/blender/apercu/<nom>.png` sert les aperçus de `$TMPDIR/klody_blender/`
  et rien d'autre (nom exact pris dans le dossier, PNG seulement, liens
  symboliques écartés, `Cache-Control: no-store`) ;
- le résultat d'un outil `mcp__blender__*` rendu au modèle par le WebSocket se
  termine par l'image markdown à recopier. L'adresse porte la date de
  modification du fichier : `apercu_Homme.png` est réécrit sous le même nom.

Un `output_path` hors de ce dossier ne reçoit pas de lien (la route ne le
servirait pas). La CLI et le canal iMessage ne reçoivent pas la ligne : une
adresse `127.0.0.1` n'y servirait à rien. `KLODY_API_URL` change l'adresse
annoncée (défaut `http://127.0.0.1:8000`, celle que l'app a en dur).

Essai réel (API de la branche sur :8001, routeur et `brain` réels) : « une femme
en tenue de sport » ⇒ 37,9 s, un appel, l'image markdown en tête de la réponse,
image servie identique au fichier. ⚠️ Non vérifié dans la fenêtre de l'app
elle-même avant déploiement : son chat rend le markdown par `react-markdown`,
dont le rendu d'image par défaut n'a pas été regardé à l'écran.

## Enfant : à sa taille, toujours habillé — 16 décembre 2026

Vécu le 2026-12-16 dans l'app : « Cree moi un enfant en 3D », juste après un homme.

| défaut | cause | remède |
|---|---|---|
| « Outil inconnu », puis 8 scripts à tâtons, ~20 min | la demande ne disait pas « Blender » : aucun outil Blender chargé pour ce tour | alias `en 3d`, `personnage 3d`, `modele 3d`, `modelisation 3d` (`tools/context_selection.py`) |
| `gender='enfant'` refusé | seuls `homme` et `femme` existaient | `enfant`, `garçon`, `fille` : corps + âge par défaut de 8 ans |
| enfant de 1,80 m | `height_m` valait 1,80 par défaut, quel que soit l'âge | `height_m=0` = taille de l'âge (table `_TAILLES`, 1 à 18 ans) |
| corps nu, teinte argile, musclé comme un adulte | rien n'habillait d'office, `muscle=0.7` | voir la règle ci-dessous |

**Règle du code, pas de la consigne** : sous 18 ans (`_MAJORITE`), le personnage est
toujours en style `modulable`, habillé d'une tenue complète et couvrante
(`_TENUE_MINEUR` : `decontracte` ou `costume` ; `sport` — haut court — et `travail` —
short — sont remplacés), `clothes` est ignoré, `full_anatomy` refusé, `muscle` plafonné à
0,4. Aucun repli vers le corps sculpté (adulte) ni vers le mannequin géométrique : si les
packs manquent, l'outil refuse au lieu de rendre un corps nu. Le résultat le dit dans
`mineur`, avec ce qui a été écarté.

**Adulte** : le corps sculpté reste un mannequin neutre par défaut. Le résultat porte
désormais `anatomie`, qui dit comment obtenir l'anatomie complète (`full_anatomy=true`,
homme adulte, style `sculpte`) — et qu'elle n'existe pas sur le corps modulable.

Vérifié à l'image (garçons de 4, 8 et 10 ans, fille de 8 ans, adolescent de 16 ans) et
par `verify_personnage_runtime.py` (65 contrôles).

## Chevilles : la chaussette ne traverse plus le pantalon — 16 décembre 2026

Deux taches blanches aux chevilles du jean, prises d'abord pour de la peau. Corps passé
en rouge et chaussures en vert : c'était la **chaussette de la chaussure** (`shoes04`,
`shoes02`, `shoes01`) qui traversait le tissu. `_rentrer_sous_le_pantalon` masque tout ce
qui, de la chaussure, monte plus haut que l'ourlet le plus bas des vêtements (+ 15 mm à
1,80 m). Jupe ou short : l'ourlet est au-dessus de la chaussure, rien n'est masqué, la
chaussette reste visible. Vérifié à l'image sur huit tenues, avec et sans squelette.
