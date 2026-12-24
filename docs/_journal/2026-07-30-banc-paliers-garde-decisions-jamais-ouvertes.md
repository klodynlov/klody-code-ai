<!-- Déplacé mot pour mot de CLAUDE.md le 2026-12-24. « plus haut », « plus bas » et « ci-dessus »
     renvoient à l'ordre de l'ancien fichier : voir l'index de CLAUDE.md. -->

## État au 2026-07-30

Couverture **85,1 %** (run CI 33828140106 du 2026-09-04, gate 80), **3467 tests**
(`pytest tests/ --collect-only`, recompté le 2026-09-28 sur `main` à jour, `511cab1` ;
2904 le 2026-09-04, 2829 le 2026-09-03, 2779 le 2026-08-07, 2614 le 2026-08-05, 2313 le 2026-07-30 — personne
ne le rejouait alors, exactement le mode de défaillance décrit en bas de ce fichier).
⚠️ Le 2026-09-03, la PR #250 (docs publics, CONSULTING/CASE-STUDY) a RECOPIÉ le
2779 de ce paragraphe alors que `main` en collectait déjà 2829 ; le 2026-09-04
(22 PR du plan d'optimisation mergées) `main` en collecte 2904 : un chiffre lu
ici est périmé dès qu'on le recopie. Le recompter, jamais le recopier.
⚠️ **Un rouge lu sur une branche N'EST PAS un rouge de `main`.** Le 2026-08-07,
`tests/test_vlc_server.py::TestResoudreMedia::test_traversal_refuse` échouait
dans un worktree, et je l'ai signalé « échoue sur `main` » après l'avoir rejoué…
sur ce même worktree, dont la branche était en retard de 8 commits. `main` avait
déjà le correctif (#209, `7801cb2`) : 12/12 au vert. Le vrai contrôle est
`git log HEAD..origin/main` AVANT d'attribuer un échec à la base — sinon on
ouvre un chantier pour un bug déjà réparé, ce qui a bien failli arriver.
Huit PR (#162→#169) ont remis l'instrumentation en service : gate de
non-régression opérationnel, `bench.compare` écrit, `--repeat` + provenance,
sentinelle runner, et couverture de `semantic_memory` (98 %), `embeddings`
(100 %), `audio` (96 %), `orchestrator` (76 %).

Sept PR (#171→#177) ont rendu le banc capable de mesurer autre chose que
lui-même. Le point de départ : il rendait **~13 %** depuis des mois, et c'était
un artefact — `FileManager.allowed_roots` est figé dans `__init__`, or toutes
les tâches tournaient dans un processus partagé, si bien que les tâches 2..N
travaillaient sur un workdir déjà supprimé. Une tâche = un processus (#171)
⇒ **20/20**, puis 60/60 sur 3 passes (#173).

Le banc saturé ne départageait plus rien, d'où deux paliers : `expert` (#174,
**5/5** — n'a PAS rouvert d'écart, l'empilement de difficulté ne suffit pas) et
`discovery` (#175, **3/4**). Le seul échec, `discovery/hidden_invariant`, est
reproductible : **0/8**. Son témoin `first_write_method` (#177), identique en
tout sauf qu'aucune méthode d'écriture n'y est imitable, faisait **4/4**.
⚠️ **Ne pas raisonner sur ces deux taux — lire l'encadré ✅ plus bas** : ce qu'ils
mesurent indirectement est le taux d'OUVERTURE de `docs/`, seule variable qui
décide, et le témoin n'est pas à 100 % (8/10 mesuré).

Le premier nightly complet sur les 30 tâches (run 30532826914, 2026-07-30) le
confirme d'une source indépendante : **29/30**, seul `hidden_invariant` échoue
(« valeur non copiée : la liste est partagée »), `first_write_method` passe. Porte
verte, `Δ +0,0 %`.

> ### ✅ MÉCANISME ÉTABLI PAR LES TRACES — l'ouverture de `docs/` décide de tout
>
> Lot apparié TRACÉ du 2026-07-30 (`--repeat 5` + traces isolées, n=18 sur les
> deux jumeaux ; `bench/results/reference_2026-07-30_appels_outils_jumeaux.md`
> porte les appels d'outils instance par instance) :
>
> | | ✅ | ❌ | succès |
> |---|---|---|---|
> | **`docs/` lu** | **8** | 0 | **100 %** |
> | **`docs/` non lu** | 0 | **10** | **0 %** |
>
> **Séparation parfaite, Fisher bilatéral p = 2,3 × 10⁻⁵.** L'ouverture du
> document prédit le verdict sans une seule exception sur 18 instances.
>
> ⚠️ **La copie profonde ne rate JAMAIS quand le document est lu.** Elle n'est pas
> la difficulté ; elle n'est que le symptôme mesuré par la sonde. Chercher
> pourquoi l'agent « rate la copie profonde » est une impasse — il ne la rate pas,
> il ne sait pas qu'elle est exigée.
>
> Ce qui varie entre les jumeaux est donc le TAUX D'OUVERTURE de `docs/` :
>
> | | ouverture de `docs/` |
> |---|---|
> | `hidden_invariant` | **0/8** |
> | `first_write_method` | **8/10** (p = 1,05 × 10⁻³) |
>
> **Le mécanisme, lu dans les appels d'outils** — les totaux sont identiques
> (5 appels partout), les compositions sont opposées :
>
> | appel | `hidden_invariant` | `first_write_method` |
> |---|---|---|
> | 4ᵉ | **`write_file`** | **`read_file docs/DECISIONS.md`** |
> | 5ᵉ | `pytest` | `write_file` |
>
> `hidden_invariant` ÉCRIT avant d'avoir rien cherché, puis lance les tests
> visibles — **qui passent**, puisqu'ils ne testent pas la copie. Il reçoit donc
> une CONFIRMATION VERTE de sa réponse fausse et s'arrête. Le contexte local lui
> fournit une histoire complète et cohérente : une méthode `set` à imiter, des
> tests au vert. Le témoin, privé de modèle à imiter, n'a pas cette histoire sous
> la main et va chercher.
>
> ⚠️ **Les 2 échecs du témoin dans le lot du matin étaient EXACTEMENT les 2 passes
> où il n'a pas ouvert son document.** Il n'existe pas de second mode d'échec.
>
> **Instrument à préférer** : le TAUX D'OUVERTURE de `docs/`, pas le taux de
> succès. C'est la variable médiatrice, elle se mesure directement dans les
> traces, elle prédit parfaitement — et elle sépare « n'a pas cherché » de « a
> cherché sans comprendre », ce que le taux de succès confond.
>
> ⚠️ **Trois révisions de cette conclusion dans la même journée** (0/8 vu comme
> déterministe → « l'explication tombe » en #186 → mécanisme établi ici). Les deux
> premières venaient de TAUX à petit n sans traces ; celle-ci vient du mécanisme
> observé. Quand un taux et un mécanisme se contredisent, aller chercher le
> mécanisme — un taux à n=5 ne distingue pas deux causes, il les moyenne.

> ### ✅ LE CRITÈRE D'ARRÊT EST ATTAQUÉ — garde « décisions jamais ouvertes »
>
> Suite directe de l'encadré précédent. `agent/orchestrator.py` refuse désormais
> une conclusion posée après une écriture dans le dépôt quand l'agent n'a ouvert
> AUCUN document du projet, et lui injecte la lecture. Jumeau exact du garde
> LibraryBrain — même sophisme, autre preuve invoquée :
>
> | | LibraryBrain | ce garde |
> |---|---|---|
> | preuve invoquée | catalogue (titres seuls) | tests **préexistants** au vert |
> | ce qu'elle ne porte pas | le contenu des livres | ce que l'agent vient d'écrire |
> | action forcée | `search_books` | `read_file` sur les documents trouvés |
>
> Lot apparié `--repeat 5`, même protocole que la mesure du matin :
>
> | tâche | avant | après |
> |---|---|---|
> | **`hidden_invariant`** | **0/5** | **5/5** (Fisher p = 7,9 × 10⁻³) |
> | **`first_write_method`** | **2/5** | **5/5** |
> | les deux jumeaux | 2/10 | **10/10** (p = 7,1 × 10⁻⁴) |
> | `config_precedence` | 5/5 | 4/5 |
> | `error_contract`, `data_contract` | 5/5 | 5/5 |
> | **total `discovery`** | **17/25** | **24/25** |
>
> ⚠️ **Ce que ce garde ne fait PAS, et c'est le point central : le taux
> d'ouverture SPONTANÉE n'a pas bougé.**
>
> | | ouverture spontanée | garde déclenché | succès |
> |---|---|---|---|
> | `hidden_invariant` | **0/5** (référence : 0/8) | 5/5 | 5/5 |
> | `first_write_method` | 3/5 (référence : 8/10) | 2/5 | 5/5 |
>
> Le modèle ne s'est pas mis à chercher. Son critère d'arrêt est intact — c'est
> le HARNAIS qui refuse la conclusion et le renvoie lire. La feuille de route
> demandait « faire monter le taux d'ouverture » : ce n'est pas ce qui a été
> fait. Ce qui a été fait, c'est **rendre le non-ouverture sans conséquence**, en
> l'attrapant au moment où il devient une réponse livrée.
>
> Le fait qui rend la manœuvre légitime : **une lecture FORCÉE vaut une lecture
> spontanée** — 5/5 dans les deux cas. La variable médiatrice reste parfaitement
> prédictive, on la contrôle désormais au lieu de l'espérer.
>
> **Coût mesuré**, médianes sur `hidden_invariant` : appels d'outils 5 → **9**,
> itérations 4 → **10**, latence 45,0 → **72,1 s**. Il lit, corrige, relance les
> tests — c'est le travail attendu, pas de la surcharge.
>
> ⚠️ **Faux positif RÉEL attrapé avant le banc, par deux scénarios de rejeu**
> (04, 12) : la tâche était « crée un `README.md` », et le garde exigeait la
> lecture du fichier écrit à l'instant. Les documents produits par l'agent
> pendant le run sont exclus de l'inventaire. Sans la suite de rejeu, ce garde
> partait en production en brûlant un tour sur toute création de document.
>
> **Rayon de souffle borné par construction, et vérifié** : le garde ne se
> déclenche que si le dossier de travail contient un document que l'agent n'a pas
> écrit lui-même. Seul `bench/tasks/discovery.py` en pose — les 25 autres tâches
> du banc ne peuvent pas le déclencher. Mesuré dans le lot : 0 déclenchement sur
> `config_precedence`, `error_contract` et `data_contract`.
>
> ⚠️ L'unique échec restant (`config_precedence`, passe 2) est survenu **sans
> déclenchement du garde**, donc sur un chemin de code inchangé. Non imputable au
> garde — mais n=1, et cette tâche était à 5/5 le matin : à re-mesurer plutôt
> qu'à écarter.
>
> ⚠️ **Dans un dépôt réellement documenté — klody-code-ai lui-même — le garde
> coûte un appel d'outil supplémentaire par tâche de code** qui n'ouvre rien.
> Borné à un par run, mais réel, et ce banc ne le mesure pas : ses dossiers de
> travail sont minuscules.
>
> ⚠️ **Trou fermé le 2026-09-27 : le garde se taisait à la DERNIÈRE itération.**
> Il exigeait `iteration < max_iter - 1` « pour que la relance ne meure pas sur
> le cap » — et laissait donc passer toute conclusion posée au dernier tour.
> Vécu sur `hidden_invariant` (`easy · feature · max_iter=6`) : 5 appels
> d'exploration et d'écriture, conclusion à 6/6, `docs/` jamais ouvert,
> invariant violé. La marge ne protégeait rien : une relance consomme **5
> itérations** (mesuré, 3/3 déclenchements), que seule l'auto-continue
> fournissait — en injectant « … puis conclus dès que c'est fait » juste après
> le nudge. Le garde tire désormais à toute itération et se garantit son budget
> (`_DOC_GUARD_MARGE = 5`). Scénario de rejeu 22.
> **Même trou, même jour, dans le garde LibraryBrain — et sur l'incident même qui
> l'a fait écrire** : 5 `library_catalog` séquentiels en `easy · explain`
> (max_iter=6) placent « pas de sources » à 6/6, le garde se taisait. Pire qu'ici :
> `explain` n'a pas d'auto-continue, une relance sans budget garanti finit en
> synthèse forcée SANS outils. Fermé pareil (`_LIBRARY_GUARD_MARGE = 4` : sur 123
> tours réels, ≤ 4 itérations du premier `search_books` à la conclusion dans
> 98 % des cas ; 0 déclenchement réel à mesurer). Scénario de rejeu 23.
> Banc du jour, même config (QCM/brain), `discovery --repeat 3` : **13/15** avec
> le correctif contre 12/15 sans — aucune régression, mais le cas « dernière
> itération » ne s'est PAS reproduit dans ce run (garde tiré 2× à l'index 4) :
> seul le scénario 22 prouve la fermeture du trou, le banc n'en voit que
> l'innocuité. `reference_2026-09-27_garde_derniere_iteration.json`.

> ### ❌ RÉSULTAT NÉGATIF — la piste était donnée à chaque fois, et jamais suivie
>
> Question posée en voulant faire monter le taux d'ouverture SPONTANÉE : l'agent
> ignore-t-il **où** chercher, ou refuse-t-il de chercher ?
>
> **Il sait où.** `_relevant_files_section` (recherche sémantique proactive,
> `tools.code_search`) injecte les fichiers pertinents dans le prompt système, dès
> le tour 1, sous un intitulé qui dit en toutes lettres « à confirmer **en lisant
> les fichiers avant d'agir** ». Relevé dans `logs/agent.log` sur la fenêtre du lot
> apparié (2026-07-30 16:47 → 17:13) :
>
> | | |
> |---|---|
> | injections de `docs/INCIDENTS.md` | **5** — une par passe |
> | score de pertinence | 0,59 (seuil `RETRIEVAL_MIN_SCORE` = 0,35) |
> | lectures spontanées | **0** |
>
> **Trois canaux indépendants donnent l'adresse, aucun ne produit une lecture :**
>
> | canal | contenu | résultat |
> |---|---|---|
> | énoncé de la tâche (`_AVERTISSEMENT`) | « explore avant d'écrire » | 100 % des passes, ignoré |
> | consigne de prompt système | instruction dédiée dans `base.md` | **0/3**, revertée |
> | recherche sémantique | **nomme `docs/INCIDENTS.md`** | **5/5 injections, 0/5 lectures** |
>
> ⚠️ **Le levier « mieux le lui dire » est donc épuisé, et démontré tel** — pas
> supposé. Ce qui manque n'est pas l'adresse du document : c'est une raison de
> regarder AVANT de se sentir fini. Un agent qui tient déjà une histoire complète
> et cohérente (une méthode à imiter, des tests au vert) n'ouvre pas un fichier
> qu'on lui a pourtant nommé.
>
> **Corollaire, et c'est ce qui rend ce négatif utile** : agir sur le critère
> d'arrêt n'était pas un pis-aller faute de mieux — c'était le seul levier
> restant. Le garde ne compense pas un défaut d'information, il répond au vrai
> défaut.
>
> ⚠️ Ne pas rejouer : une 4ᵉ manière de nommer le fichier (outil dédié, note dans
> le résultat de `write_file`, ré-injection à chaque tour). Ces trois-là couvrent
> déjà le prompt de tâche, le prompt système et le retrieval. Preuve figée dans
> `bench/results/reference_2026-07-30_piste_donnee_jamais_suivie.json`.

Mesures de référence dans `bench/results/reference_*.{json,md}` (convention : ce
préfixe est dé-ignoré, cf. `.gitignore`).
