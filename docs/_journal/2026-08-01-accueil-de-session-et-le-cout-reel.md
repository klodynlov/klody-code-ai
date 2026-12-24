<!-- Déplacé mot pour mot de CLAUDE.md le 2026-12-24. « plus haut », « plus bas » et « ci-dessus »
     renvoient à l'ordre de l'ancien fichier : voir l'index de CLAUDE.md. -->

## État au 2026-08-01 — accueil de session, et le coût réel du prefill

PR #191. Le fil : la CLI *affirmait* des choses qu'elle pouvait dériver ou
sonder, et l'écran d'accueil en était la vitrine.

- La bannière annonçait « Powered by **Ollama** » en dur quel que soit
  `BACKEND`, et affichait `MODEL_NAME` — le modèle du mode *ollama* — même en
  `BACKEND=mlx`, où l'agent parle à `MLX_MODEL`. Elle se contredisait à l'écran :
  la toolbar affiche déjà `orchestrator.llm.model`, deux lignes plus bas. Tout
  est dérivé désormais (`_backend_label()`, `LLM_MODEL`).
- `/status` sondait Ollama **inconditionnellement** et affichait « ✗ hors ligne /
  `ollama serve` » en mode mlx, où Ollama n'est ni le backend LLM ni le
  fournisseur d'embeddings. Il sonde la cible réelle, et n'affiche Ollama que
  s'il sert vraiment. Sinon la ligne dit « **non sondé** » plutôt que d'inventer
  un verdict — vérifier `st` imposerait de charger bge-m3 en processus.
  - ⚠️ Sonde de **disponibilité**, jamais de résolution d'alias : aucune
    complétion. Une complétion peut charger 44 Go ou rendre 503 — c'est le
    préflight du nightly qui fabriquait sa propre panne. Un test le verrouille
    **sur les URL réellement appelées**, pas sur le texte affiché.

> ### ✅ MESURÉ — le prefill des schémas d'outils coûte ~4,1 s, et c'est la
> ### VARIANCE qui décide, pas le coût
>
> Relevé complet : `bench/results/reference_2026-08-01_plancher_accueil.md`
> (`scripts/mesure_plancher_accueil.py`, gateway `:8090`, `brain` →
> Qwen3.6-35B-A3B-8bit).
>
> | bras | 1ᵉʳ appel | à chaud |
> |---|---|---|
> | `plancher` (1 token, sans outils) | **6,52 s** | 0,13 s |
> | `accueil` (~60 tokens, sans outils) | 0,46 s | **0,37 s** |
> | `avec_outils` (+ 69 schémas) | 4,06 s | 0,37 s |
>
> Balayage à cache froid garanti (deux tailles d'outils = deux préfixes) :
>
> | outils | tokens¹ | médiane | Δ vs palier 0 |
> |---|---|---|---|
> | 0 | 0 | 0,47 s | — |
> | 17 | 2 883 | 1,23 s | 0,76 s |
> | 34 | 5 573 | 2,04 s | 1,57 s |
> | 69 | 12 291 | **4,58 s** | **4,11 s** |
>
> ¹ compte **heuristique** (`tokenizer_is_exact() = False` sur les deux
> machines). La monotonie se lit sur le nombre d'outils, qui est exact.
>
> **Ça réconcilie deux chiffres qui semblaient se contredire** : 4,06 s = le
> prefill NON CACHÉ des 69 schémas, 0,37 s = le même appel une fois le préfixe
> en cache. Il ne manquait pas une mesure, il manquait une variable.
>
> ⚠️ **La conclusion qui dépasse l'accueil** : le **premier tour de chaque
> session** paie ces ~4,1 s, accueil ou pas. C'est une taxe de démarrage de
> l'agent lui-même, et tout ce qui invalide le préfixe (outil ajouté, schéma
> modifié, serveur MCP qui apparaît) la fait re-payer. La bascule de modèle
> figurait dans cette liste par principe — **mesurée le jour même : elle n'en
> fait PAS partie** (encadré suivant).

> ### ✅ MESURÉ — la bascule `brain` ↔ `coder` ne re-paie PAS le prefill
>
> Run 3 du même relevé (`--bascule`, 69 outils dans CHAQUE appel, amorçage
> exclu ; JSON : `reference_2026-08-01_bascule_brain_coder.json`) :
>
> | phase | médiane (n=3) |
> |---|---|
> | alternance · `brain` | 0,23 s |
> | alternance · `coder` | 0,22 s |
> | témoin · `brain` (sans bascule) | 0,24 s |
> | **écart alternance − témoin** | **−0,01 s** |
>
> Là où « prefill re-payé » exigeait ~+3,7 s. **Chaque modèle garde son cache
> de préfixe** : la bascule du routeur est gratuite en régime chaud, seul le
> chargement initial de `coder` (30 Go, 8,3 s) se paie, une fois par session.
> Alias distincts vérifiés par la réponse (8bit / UD-4bit) — le garde « même
> modèle des deux côtés » n'a pas eu à rougir.
>
> ⚠️ **Un écart nul admettait DEUX lectures**, et le run seul ne les séparait
> pas : cache touché — ou champ `tools` JETÉ par le gateway, auquel cas rien
> n'avait été mesuré. 0,23 s pour 12,5 k tokens de schémas est le même chiffre
> dans les deux cas. `scripts/controle_prefill_outils.py` tranche dans un même
> run : `prompt_tokens=13 802` avec outils contre 38 sans — le juge est le
> compte rendu par le backend, pas la latence — +3,7 s à froid (cohérent avec
> le balayage, protocole indépendant), effondrement 3,90 → 0,18 s au rejeu.
> Les 0,23 s sont des cache-hits réels.
>
> ⚠️ **Ce que ça n'établit PAS** : mesuré sur préfixe court et FIXE. En session
> réelle, l'historique de conversation change le préfixe entre deux passages
> sur le même modèle, et le cache rate alors pour une raison étrangère à la
> bascule. Le run dit « la bascule en soi n'invalide rien », pas « le cache
> survit à tout ».

**`agent/greeting.py`** — accueil de session généré, en tâche de fond. Ce n'est
pas le coût qui interdisait le synchrone (0,37 s est invisible), c'est la
**variance** : 0,13 s ou 6,52 s pour le même appel, sans moyen de savoir lequel
à l'avance. Thread démon lancé **avant** `Orchestrator(...)` (découverte MCP,
réseau) et la sonde LibraryBrain — ce temps est déjà payé — puis attente bornée
(`GREETING_DEADLINE_S`, 1,5 s) et repli muet sur un accueil composé localement.
L'appel ne porte **aucun schéma d'outil** : ~150 tokens contre ~12,3 k.

- Le micro-prompt est **identique** à celui de `scripts/mesure_plancher_accueil.py` :
  le faire diverger rendrait le 0,37 s caduc sans que rien ne rougisse.
- ⚠️ Effet de bord assumé : lancer la CLI **réveille `brain`**, modèle partagé
  avec Library Brain et KlodyAI (`pinned`). `GREETING_ENABLED=false` coupe
  l'appel, le socle local reste.
- **Non fait, délibérément** : le chemin websocket. Il demanderait un type de
  message que klody-ui (hors dépôt) ne sait pas afficher, plus une garde par
  session — un client qui bat déclencherait un appel `brain` par battement.

### Ce qui reste à faire

1. ~~Enregistrer un runner self-hosted~~ — **fait**, `klody-mac` en ligne
   (labels `self-hosted, macOS, ARM64, klody`). Le nightly tourne de bout en
   bout depuis le 2026-07-30 (run 30534579266, **30/30**, porte verte).
2. ~~Promouvoir une baseline~~ — **fait** (#172 pour 20/20, promue à 30 tâches,
   puis **re-promue à 30/30 le 2026-07-30 au soir**, après le garde du point 4.
   Elle ne fige plus aucun échec attendu.) Trois runs complets à 30/30 la
   précèdent — local, nightly sur le runner, puis un run FRAIS pour la
   promotion elle-même : promouvoir le run qui a servi à plaider la
   non-régression aurait été circulaire.
   - ⚠️ **Figer un échec attendu dans une baseline ne rend pas la porte neutre,
     il la DESSERRE.** Tant qu'elle était à 96,7 %, il fallait **4** tâches
     cassées pour rougir ; à 100 % il en faut **3**. L'arithmétique en
     pourcentage donne du mou dès que la référence n'est plus parfaite.
   - ⚠️ **Le tableau de sensibilité de `bench/gate.py` était FAUX d'une unité**
     sur toute sa colonne `29/30` (2/3/4 annoncés, 3/4/5 réels), du matin au
     soir du 2026-07-30. La justification écrite du passage 0.10 → 0.09 en
     découlait : elle prétendait ramener la porte à 3 tâches, il en fallait 4 —
     **la porte est restée plus lâche qu'annoncé toute la journée**. Le tableau
     avait été calculé de tête, dans le commit même qui changeait le seuil.
     Corrigé par mesure, et `tests/test_gate_sensibilite.py` le verrouille
     désormais case par case. **Un commentaire qui chiffre une sensibilité EST
     un réglage** — et un réglage que rien ne vérifie finit par mentir.
3. ~~Mesurer le taux, puis le mécanisme~~ — **fait** le 2026-07-30 : l'ouverture
   de `docs/` décide de tout, séparation parfaite sur n=18 (encadré ✅).
   - ⚠️ La consigne de prompt a DÉJÀ échoué (0/3, `base.md`, tracé identique,
     revertée). Ne pas la rejouer telle quelle.
   - Se juge sur le TAUX D'OUVERTURE, pas sur le taux de succès : il est
     parfaitement prédictif, et il sépare « n'a pas cherché » de « a cherché
     sans comprendre ». `--repeat 5` minimum, traces capturées
     (`PYTHONUNBUFFERED=1`, sinon les en-têtes du parent se désynchronisent de
     la sortie des sous-processus et l'attribution est fausse).
4. ~~Attaquer le critère d'arrêt~~ — **fait** le 2026-07-30 : garde
   « décisions jamais ouvertes » dans `agent/orchestrator.py`, `discovery` à
   **24/25** (encadré ✅). Ce qui reste ouvert :
   - **Le taux d'ouverture SPONTANÉE est toujours 0/5** sur `hidden_invariant`.
     Le garde compense, il ne corrige pas. ⚠️ **Et ce n'est PAS un problème
     d'information** — encadré ❌ ci-dessous. Le levier « mieux le lui dire » est
     épuisé, sur trois canaux indépendants.
   - **Mesurer le coût sur un vrai dépôt** : un appel d'outil de plus par tâche
     de code qui n'ouvre aucun document. Le banc ne peut pas le voir, ses
     dossiers de travail sont vides de documentation hors `discovery`.
   - ~~Re-promouvoir la baseline~~ — **fait** le soir même (cf. point 2). Elle
     est à **30/30**, `hidden_invariant` comprise.
5. ~~Trancher l'A/B cerveau~~ — **clos par décision** le 2026-07-29 : on garde
   Qwen3.6-35B-A3B. Trois raisons, dans l'ordre où elles ont compté : à 20/20
   partout et `tool_calls_cassés` à 0, le banc n'avait **aucune marge** pour
   départager deux modèles (c'est ce qui a motivé les paliers `expert` et
   `discovery`) ; gpt-oss-120b n'est pas sur la machine ; et `brain` est le
   modèle **partagé** avec Library Brain et KlodyAI, donc basculer l'alias
   changeait ces applications aussi. Depuis, `KLODY_CORE_BRAIN_MODEL` existe
   côté klody-core — un futur A/B passe par une entrée dédiée du registre,
   pas par une surcharge de `brain`.
6. ~~Mesurer la bascule `brain` → `coder`~~ — **fait** le 2026-08-01 :
   **elle ne re-paie pas le prefill**, écart −0,01 s là où « re-payé » exigeait
   ~+3,7 s (encadré ✅ « la bascule ne re-paie PAS »). La conclusion n'a été
   posée qu'après le contrôle de validité (`controle_prefill_outils.py`) — un
   écart nul aurait aussi bien pu dire « le gateway jette `tools` », et le
   `prompt_tokens` du backend a tranché (13 802 vs 38).
   - Reste ouvert : le coût du garde « décisions jamais ouvertes » sur un
     vrai dépôt documenté (cf. point 4), que le banc ne peut pas voir.
