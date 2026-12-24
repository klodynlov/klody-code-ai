<!-- Déplacé mot pour mot de CLAUDE.md le 2026-12-24. « plus haut », « plus bas » et « ci-dessus »
     renvoient à l'ordre de l'ancien fichier : voir l'index de CLAUDE.md. -->

## État au 2026-08-02 — Klody a UN timbre, et il est figé

Jusqu'ici la voix parlée sortait de Qwen3-TTS 0.6B **Base**, conditionné par
aucun locuteur : le timbre était **tiré au sort à chaque phrase**. Klody n'avait
pas une voix, il en avait une par réplique — un défaut qui ne se lit nulle part,
il s'entend.

`config.VOICE_PRESET` nomme désormais un **preset de voix clonée**, transmis à
chaque synthèse (`vocalbrain generate --preset klody`, ajouté côté VocalBrain).
Le preset `klody` convertit la prise au modèle RVC **`klody_e250`** — l'epoch
retenu au test d'écoute du 2026-07-28. Conséquence utile : la voix **parlée** de
Klody est maintenant la même que sa voix **chantée** dans local-suno.

Le nom part de l'appelant, pas du profil du personnage : ce profil est un JSON
que Klody ne lit jamais, et un profil vidé ferait retomber la synthèse sur le
timbre aléatoire **sans que rien ne le signale**. Preset absent ⇒ la CLI refuse
la synthèse. Coût mesuré : **~4,7 s de RVC pour 2,6 s de parole**, dans le même
subprocess (`speak` n'importe toujours ni torch ni mlx_audio) — un `speak`
complet passe de ~3 s à **~8 s**.

> ### ❌ RÉSULTAT NÉGATIF — le clonage zero-shot TTS PARLE, et dit n'importe quoi
>
> Premier chemin essayé : clonage zero-shot à partir d'un extrait de référence
> de 12,2 s. Le câblage était à faire des deux côtés — `mlx_backend` passait
> `ref_audio` en **chaîne de caractères** là où les modèles mlx-audio attendent
> un `mx.array` (`_prepare_reference_prompt` fait `audio.ndim`), et comme leurs
> signatures finissent par `**kwargs`, le filtre laissait tout passer : **ce
> chemin n'avait jamais pu fonctionner**. Corrigé (`_load_reference_audio`).
>
> Une fois câblé, Fish S2 Pro 8bit — **seul modèle de clonage en cache** — rend
> du charabia phonétique. Transcription Whisper large-v3-turbo :
>
> | attendu | entendu |
> |---|---|
> | « La voix clonée de Klody est maintenant active. » | « La voix crueuse est le clou de la peau de l'orpective. » |
> | « Hello, this is a test of the cloned voice. » | « Hello. Hello. » |
> | « Bonjour, ceci est un test de la voix clonée. » | « Bonjour. » |
>
> Anglais comme français, **avec ou sans référence** : ce n'est pas le clonage
> qui casse, c'est le modèle. La référence, elle, est parfaite — transcrite mot
> pour mot, avant comme après RVC. Donc : rien à corriger côté preset, tout à
> jeter côté modèle.
>
> ⚠️ **Ne pas rejouer sans mesurer autrement** : le seul autre modèle de clonage
> installable est à télécharger (Qwen3-TTS CustomVoice, ~2-3 Go), et rien ne dit
> qu'il fait mieux dans cette version de mlx-audio (0.4.3). Le RVC, lui, est
> entraîné, écouté et retenu.
