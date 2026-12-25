<!-- Déplacé mot pour mot de CLAUDE.md le 2026-12-24. « plus haut », « plus bas » et « ci-dessus »
     renvoient à l'ordre de l'ancien fichier : voir l'index de CLAUDE.md. -->

## État au 2026-08-07 — la chanson était tronquée par ce que Klody ENVOYAIT

Klody avait diagnostiqué « les générateurs IA sautent des sections ou répètent le
refrain », et proposait de générer par segments puis d'assembler dans REAPER. Le
diagnostic était juste, le remède non : **le daemon fait déjà le long-format**
(`generate_song_long`, segments chevauchants recollés en cross-fade). Assembler à
la main aurait re-fabriqué le bug à l'identique.

La cause n'est pas dans le moteur, elle est dans la **requête**. Trois mécanismes
déterministes, tous vérifiés sur le code réel de local-suno et sur les
**78 chansons chantées de `library.db`** :

| # | mécanisme | mesure |
|---|---|---|
| 1 | **Trop de mots pour la durée.** Le daemon vise ~2 mots/s (`main.py::_warn_if_lyrics_too_short`, qui l'écrit) ; `generer_chanson` avait `duree_sec=30` **en dur** quelles que soient les paroles | demandes réelles à **15,3** · 6,0 · 5,7 · 5,6 · 5,3 mots/s — jusqu'à **7× la cible**. Le moteur ne peut que couper |
| 2 | **Moins de sections que de segments.** Au-delà de 120 s, `generate_song_long` fait `chunks.append(chunks[-1])` : les segments de fin **re-chantent le texte précédent** | **17/78** chansons n'avaient qu'**une** section (texte sans ligne vide ni en-tête). À 240 s = 3 segments, les 3 chantent la même chose — reproduit |
| 3 | **Rôles de section perdus.** Un bloc séparé par une simple ligne vide devient `section_2`, `section_3`… et `section_marker` rend `[verse]` pour ces noms inconnus | **10/78** avaient au moins une clé `section_N` : leur refrain n'était plus balisé comme un refrain |

> ### ⚠️ Trouvé en route : deux `[Refrain]` et le premier DISPARAÎT
>
> `_build_lyrics_from_custom` range les sections dans un **dict indexé par le nom
> d'en-tête**. Un texte qui reprend `[Refrain]` en fin de morceau écrase donc le
> premier : mesuré sur le vrai parseur, un texte à 5 blocs ressort à **4
> sections**, refrain final avalé. Ce n'est pas un risque théorique — c'est la
> forme la plus naturelle d'écrire une chanson.
>
> D'où la **numérotation** des marqueurs émis (`[chorus 1]`, `[chorus 2]`) :
> `_base_section_name` retire le suffixe côté daemon avant le mapping, la balise
> qui atteint le moteur reste canonique, et aucune section ne s'écrase.
> ⚠️ Canoniser SANS numéroter aurait donc *aggravé* le bug.

**Le correctif** — `klody_mcp/song_structure.py`, branché sur les deux chemins
(`vocalbrain_server.generer_chanson`, `klody_music_server.composer_demo`) :

- **Les paroles partent balisées.** `[Couplet 1]`, `Refrain :`, `Pont` → `[verse 1]`,
  `[chorus 1]`, `[bridge 1]`. Un bloc sans en-tête reste `[verse]` (même repli que
  le daemon) mais est **compté et signalé** : deviner qu'un bloc est un refrain
  serait transformer les paroles sans le dire.
- **La durée se déduit des paroles** quand elle n'est pas donnée — pas par
  `mots ÷ 2`, mais par la plus courte durée où **aucun segment** ne dépasse la
  cible (`duree_sans_saturation`). Le défaut fixe à 30 s était la cause n°1 ; il
  n'y a plus de défaut fixe.
- **Refus AVANT le POST** quand le rendu serait tronqué ou répété — pas après.
  Un refus qui arrive une fois la génération en file ne sert à rien : elle dure
  des minutes. `forcer=True` reste l'échappatoire, et la note dit « FORCÉ malgré ».

> ### ✅ Ce que le correctif ne fait PAS, et c'est délibéré
>
> Un texte d'un seul bloc reste **incorrigible** : à 240 s il donnera 3 segments
> identiques quoi qu'on fasse. Le module ne fabrique pas les sections manquantes,
> il **refuse** et nomme le remède (« découpe en au moins 3 sections »).
> Inventer une structure que l'utilisateur n'a pas écrite serait exactement le
> travers déjà refusé pour la traduction des requêtes CLAP.
>
> Vérifié en rejouant le circuit réel : canonicalisation seule sur un texte sans
> structure ⇒ toujours 3 segments identiques. Le garde, lui, refuse.

> ### ✅ MESURÉ IN VIVO — le débit GLOBAL masquait le seul chiffre qui décide
>
> Deux générations réelles des mêmes paroles (358 mots, 9 sections), transcrites
> à Whisper large-v3-turbo, appariement flou ligne à ligne (seuil 0,60) :
>
> | | 180 s | 228 s |
> |---|---|---|
> | débit **global** | 1,99 mots/s ✅ | 1,57 |
> | débit du **pire segment** | **2,52** ❌ | 2,00 |
> | **couverture du texte** | **65 %** (31/48 vers) | **94 %** (45/48) |
>
> **La cause, lue dans la répartition** : `split_arrangement_text` équilibre le
> **NOMBRE de sections**, pas le nombre de mots, et `plan_segment_durations` rend
> des durées **égales**. 9 sections en 2 segments ⇒ 5 + 4, soit **232 mots contre
> 126** dans deux segments de 92 s. Le premier saturait à 2,52 mots/s.
>
> **Signature causale** : les gains sont exactement dans les sections du segment
> saturé — 13/30 → **22/30** — pendant que celles du segment sain ne bougent pas
> (18/18 → 17/18, le −1 étant du bruit d'appariement). Ce n'est pas « c'est mieux
> plus long », c'est « c'est mieux là où ça saturait ».
>
> ⚠️ **Le contrôle initial ne voyait rien** : il ne regardait que le débit global,
> conforme dans les deux cas. `debit_par_segment` + `duree_sans_saturation`
> corrigent ça, et `TestPasDeDerive::test_la_repartition_des_mots_est_celle_du_daemon`
> confronte la répartition prédite au vrai `split_arrangement_text`.
>
> ⚠️ **Ce que ça n'établit PAS** : Whisper sur un mix complet (voix + instru)
> dérive phonétiquement (« ton nom » → « ton mot »), donc les pourcentages
> absolus portent du bruit. Ce qui tient, c'est la **comparaison** — mêmes
> paroles, même modèle, même seuil, et un écart concentré sur les sections
> prédites. Un pourcentage isolé de cette paire ne veut rien dire.

⚠️ **Le débit de 2 mots/s n'est pas une estimation maison** : c'est la cible que
le daemon écrit lui-même, et il avertit déjà sous 1 mot/s — mais dans un `print`
de sous-processus worker que **ni l'utilisateur ni Klody ne voient jamais**. Le
contrôle remonte ce que le daemon savait déjà, au seul endroit où ça peut servir.
- ⚠️ **Ces deux nombres n'étaient relus par AUCUN test** jusqu'au 2026-09-27 —
  angle mort resté ouvert quand #275 a réaligné le plafond. La vraie source de la
  cible est `pipeline/lyrics_generator.py::_WORDS_PER_SEC` (le message de `main.py`
  ne fait que la répéter). `TestPasDeDerive` la relit désormais, et confronte le
  seuil par COMPORTEMENT : il rejoue le vrai `_warn_if_lyrics_too_short` sur une
  grille LITTÉRALE de débits. Mutations rejouées des deux côtés (Klody et miroir du
  daemon) : 6/6 rouges.
- ⚠️ **La mesure « 65 % → 94 % » est celle du mode DÉCOUPÉ** (v1.5, deux segments
  de ~92 s) : en une passe, le pire segment EST le débit global, le même texte y
  partirait en un seul appel à 1,99 mot/s. **En une passe, la cible n'est
  corroborée que jusqu'à 1,8 mot/s** — banc local-suno du 2026-09-06, compté par
  `mots_chantes` : 1,66 ⇒ WER 5,7 %, 1,81 ⇒ 14,0 % (mêmes textes découpés : 68,7
  et 149,6 %). Le rapport du banc annonce 1,84 et 2,02 : son tokeniseur scinde les
  apostrophes. Au-delà de 1,8, l'alerte « débit serré » est une prudence, pas un
  constat.

⚠️ **Un TTS/chant cassé CHANTE quand même** — piège déjà écrit plus bas pour la
voix parlée, revécu ici : à 180 s le morceau sonnait complet, structure entière,
aucune répétition audible. Il manquait **35 % du texte**. Seul l'ASR l'a vu.

⚠️ **`_idee_to_body` bornait la durée à 120 s** en citant « bornes daemon (ge=10
le=120) » alors que le contrat était passé à **600**. Toute démo au-delà de 2 min
était donc silencieusement coupée de moitié. Corrigé — et les constantes
recopiées de local-suno sont désormais **relues dans le vrai dépôt** par
`tests/test_song_structure.py::TestPasDeDerive`.

⚠️ **Ce garde anti-dérive s'est d'abord sauté en silence**, écrit en import
direct : les deux dépôts ont un module `config` (et un `main`), et celui de
klody-code-ai est déjà dans `sys.modules` quand la suite tourne — `pytest -rs`
disait « local-suno présent mais non importable ». Il tourne maintenant dans un
**sous-processus** avec l'interpréteur et le cwd de local-suno, et sa capacité à
rougir a été vérifiée en cassant une constante exprès. Un test sauté est
indiscernable d'un test vert : c'est le mode de défaillance du dépôt, reproduit
ici en écrivant le garde-fou censé le prévenir.

⚠️ **Non fait, et pas par oubli** : aucune consigne ajoutée au prompt système. Le
levier « mieux le lui dire » est déjà mesuré épuisé sur trois canaux (encadré ❌
plus haut). La docstring de l'outil porte la règle — c'est ce que le modèle lit
au moment de choisir ses arguments — et le **refus de l'outil** est le garde-fou.

> ### ✅ 2026-09-27 — le daemon chante en UNE passe, et le garde anti-dérive l'a vu
>
> `TestPasDeDerive` a rougi (`600.0 == 120.0`) : local-suno `3fddc2c`
> (2026-09-09) a passé `ACESTEP_MAX_SEGMENT_SEC` à **600 s en v1.5** (défaut),
> 120 s en v1. Motif côté daemon : WER ~68 % en segments contre 2,7 % / 19,1 % en
> une passe. `split_arrangement_text` et `plan_segment_durations` n'ont pas
> bougé ; seul le plafond a changé. Vérifié in vivo dans `daemon.log` : les
> 3 rendus > 120 s depuis le 09-09 (165, 165, 180 s) sont partis en un seul appel
> ACE-Step, et la dernière ligne « Long-format » précède le changement.
>
> Resté à 120, `song_structure` calculait contre un découpage disparu : durée
> déduite gonflée (témoin à 9 sections : **218 s au lieu de 169**, chant étiré),
> avertissements sur un segment fantôme, refus « RE-CHANTERONT » de textes que le
> daemon rend intégraux. Aucune génération de Klody n'en a pâti — 0 session à
> marqueurs numérotés dans `library.db` depuis le 09-09 — mais c'était faux.
>
> - **Le mécanisme n° 2 (sections < segments) ne mord plus qu'en mode DÉCOUPÉ**
>   (v1, ou `ACESTEP_MAX_SEGMENT_SEC=120` côté daemon). En nominal, le plafond
>   (600) égale la durée maximale du contrat : jamais plus d'un segment. Le code
>   reste, il reste testé — sous la fixture explicite `chanson_decoupee`.
> - `plafond_segment()` réplique la **règle** (défaut selon `ACE_STEP_VERSION`,
>   surcharge prioritaire), confrontée au vrai `config.py` sur la même matrice que
>   local-suno, `.env` neutralisé. Un second test, `.env` compris, dit si le daemon
>   de CETTE machine est surchargé : deux tests, deux diagnostics.
> - ⚠️ Les sondes tournent avec les deux variables PURGÉES : le daemon tourne sous
>   launchd, qui ne les pose pas. Les hériter du shell rendait la suite
>   dépendante de l'environnement du développeur — attrapé en l'exportant exprès.
> - La sonde passe par le **vrai** `generate_song_long` (moteur remplacé par un
>   enregistreur) au lieu de recopier sa boucle `chunks.append(chunks[-1])`, et
>   `test_le_verdict_de_repetition_est_celui_du_daemon` exige que Klody refuse
>   « RE-CHANTERONT » **SSI** le daemon re-chante, dans les deux modes. Mutation
>   de cette boucle dans un miroir de local-suno : seul ce test rougit — la copie
>   recopiée l'aurait laissé passer.
