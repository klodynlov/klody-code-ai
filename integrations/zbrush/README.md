# ZBrush MCP pour Klody

Mise en service le 16 décembre 2026 : Maxon ZBrush 2026.1.2 (CPython 3.11.9 embarqué,
API `zbrush.commands`), même place que Blender dans `KLODY_MCP_SERVERS`.

```
Klody API → http://127.0.0.1:8106/mcp → 127.0.0.1:9879 → ZBrush ouvert
           (klody_mcp/zbrush_server.py)  (plugin/klody_zbrush_bridge.py)
```

## Les deux pièces

- **Le pont**, `plugin/klody_zbrush_bridge.py`, tourne DANS ZBrush. ZBrush exécute au
  démarrage tous les `*.py` des dossiers de `ZBRUSH_PLUGIN_PATH`. Il écoute
  `127.0.0.1:9879` (9876 Blender, 9877 KlodyBridge, 9878 Ableton) : une ligne JSON
  `{"op": "exec", "code": …}` → le code tourne avec `zbc` et rend `result`.
- **Le serveur MCP**, `klody_mcp/zbrush_server.py` (venv du dépôt, fastmcp), lancé par
  `scripts/start-zbrush-mcp.sh --http` sous `com.klody.zbrush-mcp`. Log :
  `~/Library/Logs/klody-zbrush-mcp.log`. À son démarrage il AJOUTE le dossier du pont à
  `ZBRUSH_PLUGIN_PATH` de la session launchd (`launchctl setenv`) : un ZBrush ouvert
  depuis le Dock charge le pont. Rien n'est copié dans `/Applications`.

## Outils (8)

| outil | rôle |
|---|---|
| `zbrush_status` | ouvert ? pont ? outil actif, mode Edit, points/faces. N'ouvre rien |
| `launch_zbrush` | ouvre ZBrush avec le pont, attend ≤ 90 s ; ne relance JAMAIS un ZBrush ouvert |
| `create_creature` | squelette de ZSpheres (y vers le haut) → Adaptive Skin lisse → couleur (globale, par partie, taches) → aperçu jugé, fond blanc en option ; `avertissements` si des branches se chevauchent |
| `create_object` | primitive (Sphere3D, Cube3D…) → PolyMesh3D sculptable → aperçu jugé |
| `create_revolution` | profil de rayons (pied → ouverture) tourné autour de y → OBJ → `Tool:Import` → aperçu jugé ; paroi épaisse étanche par défaut (vase, bol, bouteille, colonne) |
| `execute_zbrush_code` | Python libre dans ZBrush ; refuse les appels qui ouvrent un modal |
| `render_preview` | `Document:Export` en PNG + part d'image couverte ; < 0,5 % ⇒ `vide` ; `fond="blanc"` en option |
| `export_mesh` | OBJ dans `~/Documents/Klody-ZBrush/` (sous le dossier personnel seulement) |

Tout outil de création ouvre ZBrush s'il est fermé (refus de connexion seul : un délai
dépassé n'est jamais rejoué). Les aperçus vont dans `$TMPDIR/klody_zbrush` et
s'affichent dans le chat de l'app par `/api/zbrush/apercu/<nom>.png`
(`api/apercu_blender.py`, source `mcp__zbrush__`).

## Pièges relevés à la mise au point

- **Un fil Python ne tourne jamais dans ZBrush.** Première version du pont à
  `threading` : port ouvert, mais même `ping` sans réponse en 120 s. ZBrush garde le GIL
  sur son fil principal au repos. Le pont arme un **timer libdispatch sur la file
  principale** (ctypes, 50 ms) : les appels `zbc` partent du fil principal, comme le
  `bpy.app.timers` de l'addon Blender.
- **Repère ZSphere : y vers le BAS.** Squelette décrit y vers le haut ⇒ créature pattes en
  l'air. `create_creature` inverse y.
- **Adaptive Skin avec DynaMesh Resolution ≠ 0 fige les facettes** (450 k points d'aspect
  polygonal ; Deformation:Smooth par `zbc.set` n'y change rien). Résolution 0 + densité 4 :
  peau à 4 niveaux de subdivision, lisse.
- **Bouton ⇒ dialogue modal ⇒ pont muet.** `Tool:Surface:Noise` ouvre NoiseMaker ; ZBrush
  ne rend plus la main au timer jusqu'au clic sur OK. Refusés d'office :
  `Tool:Surface:Noise`, `Tool:Rename`, `LightBox`, `Tool:Load Tool`, `File:Open`,
  `zbc.message_*`, `zbc.ask_*`.
- **L'Adaptive Skin MODERNE fige ZBrush sur certains squelettes** (vécu le 2026-12-16 :
  scorpion de 43 nœuds, 5/5, dès la densité 2, DynaMesh 0 ou 128). Deux rapports `.hang`
  de macOS montrent la même pile : fil principal dans une boucle de ZBrush à 100 % CPU, GIL
  tenu, pont muet ; seul `pkill -9` rend la main. Pas une règle locale du squelette (étoiles
  de 51 nœuds, valence 8 : OK) : une combinaison d'ensemble. `Tool:Adaptive Skin:Use
  Classic Skinning` = 1 peaule le même scorpion en 0,06 s, et un dragon identique au
  moderne : `create_creature` le pose (réglage présent seulement outil ZSphere ACTIF).
- **Délai dépassé : modal ou figé, indiscernables de l'extérieur.** Mesuré le 2026-12-16 :
  NoiseMaker ouvert ⇒ fil principal de ZBrush à 100 % CPU, comme pendant le gel de la peau
  (sa boucle modale tourne à vide) ; NoiseMaker est dessiné DANS la fenêtre principale,
  aucune fenêtre de plus. Au repos, le fil principal est à ~8 % mais le processus à
  130-260 % (pool de fils) : le %CPU du processus ne dit rien. Le message nomme donc les
  deux causes et fait demander à l'utilisateur s'il voit un dialogue ; l'arrêt forcé se
  propose, Klody ne le fait jamais. (Avant, il accusait toujours un modal.)
- **ZBrush résout les chemins de façon LÂCHE.** Il ignore les sous-palettes inconnues
  quand le dernier composant nomme un bouton de premier niveau :
  `exists("Tool:Bidon:Bidule:GoZ")` = True. Vécu : `zbc.press("Tool:Selection:All")`
  (« tout sélectionner », inventé par le modèle) a pressé **GoZ ▸ All** → « No version of
  Photoshop found! » → recherche Cinema 4D → choix d'appli GoZ, qu'aucun clic en
  arrière-plan ne ferme ; ZBrush a dû être quitté. Le pont refuse toute la rangée
  `Tool:…:GoZ|All|Visible|R`, chemins construits compris.
- **Un chemin inexistant passé à `zbc.set` réussissait EN SILENCE** (`Tool:Deformation:
  Transpose X`) : Klody a rejoué 5 fois le même script sans effet. Le `zbc` du pont
  vérifie `exists()` et nomme le chemin fautif.
- **Les curseurs `Tool:Deformation:*` s'appliquent dès `zbc.set`**, mais à TOUT le
  maillage : ils ne dessinent ni col ni lèvre. Un « vase » ainsi fait est un cylindre
  bombé ; une chaîne verticale de ZSpheres donne une gourde (la peau adaptative
  arrondit tout). D'où `create_revolution` : le maillage tourné est calculé par le
  serveur (Catmull-Rom sur le profil, quads, normales vers l'extérieur, étanche avec
  paroi + fond), écrit en OBJ, puis importé. **Importer sur une primitive
  paramétrique** (Cube3D pressé juste avant) : ZBrush crée un NOUVEL outil ; importé
  sur un PolyMesh, il en REMPLACERAIT le maillage. L'import ramène l'objet dans une
  boîte ±1 (forme intacte) et nomme l'outil d'après le chemin du fichier.
- **Document vierge** : `query_mesh3d` lève « Unable to begin a Script tool
  editing-session » ; `zbrush_status` le dit (`maillage`) au lieu de « pont occupé ».
- **Aucune peinture par sommet en script.** `Color:FillObject` remplit tout l'outil.
  Couleur par partie (vécu le 2026-12-16, araignée « corps brun, pattes grises, croix
  rouge ») : la peau est exportée en OBJ — même repère que le squelette, y vers le haut,
  échelle 1 (mesuré à 1-3 %) —, chaque sommet prend la couleur de la ZSphere la plus
  proche (distance − rayon), les `#MRGB` sont réécrits (`ff` + RRGGBB, 64 par ligne,
  juste après les `v`), puis l'OBJ est réimporté sur `Tool:Cube3D` (outil `!:<chemin>`).
  En dessous de 50 k points la peau est d'abord divisée une fois (`Tool:Geometry:Divide`,
  21 k → 84 k) : sinon une tache sur l'abdomen tombe sur une poignée de sommets. Les
  taches sont ramenées sur la peau : posées « au sommet » des ZSpheres, elles ne
  touchaient que 19 sommets (la peau passe sous ce sommet), 112 une fois ancrées.
- **Fond blanc** : `zbc.set_color(255, 255, 255)` + `Document:Back`, avec
  `Document:Range` à 0, sinon le dégradé reste. `zbc.set_color` refuse les flottants
  que rend `zbc.get("Color:R")` (TypeError) : les arrondir. `Document:Back` ne se relit
  qu'en partie (canal rouge seul) : le fond est restauré en gris de même valeur, exact
  pour le fond gris par défaut.
- ❌ **Ombre portée : `Render:BPR` pressé par script n'a aucun effet** (rend la main en
  2 ms, rien de changé dans l'export, même 8 s plus tard). Non exposé.
- **Qwen passe les listes en chaîne JSON** (`"couleur": "[139, 0, 0]"`) et rejouait
  l'appel refusé 3 fois : les paramètres liste acceptent aussi la chaîne.

## Mettre à jour le pont sans relancer ZBrush

Une ligne `{"op": "reload"}` sur :9879 relit `klody_zbrush_bridge.py` dans le même
espace de noms (le timer résout `_servir`/`_exec` par leur nom à chaque tick).

## Vérifier

```bash
curl -s http://127.0.0.1:8106/health
```

```bash
.venv/bin/python -m pytest -q tests/test_zbrush_server.py tests/test_apercu_blender.py
```

Après mise à jour : `launchctl kickstart -k gui/$(id -u)/com.klody.zbrush-mcp` puis
`com.klody.api` (cache de découverte MCP). Mise à jour du PONT : `{"op": "reload"}` (ci-dessus).
