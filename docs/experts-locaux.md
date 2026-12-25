# Modèles locaux du chat

Activer les alias dans Klody Core et vérifier leur présence dans `GET /v1/models`. Dans Klody AI, utiliser `BACKEND=mlx`, une URL MLX sur la boucle locale et `KLODY_LOCAL_EXPERTS=1`, puis redémarrer le service. Conserver le modèle partagé habituel dans MLX_MODEL. Pour revenir au routage précédent, retirer le réglage KLODY_LOCAL_EXPERTS et redémarrer.

Le menu de modèles de l’interface affiche les choix disponibles. En mode Auto, le chat déclenche « Collaboration · Qwen + Nano » pour chaque demande classée difficile (`hard`), y compris en programmation. Le chat affiche le mode dans la décision de routage. La demande suivante est classée à nouveau. Les questionnaires interactifs conservent le généraliste.

Les demandes simples ou intermédiaires vont à Muse Glimmer 1.5 pour le code et à Qwen 4 pour le reste. Si la passerelle ne propose pas les deux modèles de la collaboration, le chat garde le routage individuel habituel (Muse pour le code, Nano pour les autres tâches difficiles si disponible). En cas de pression mémoire, le repli 503 configuré peut ramener un choix automatique au généraliste.

Le choix manuel d'un modèle reste prioritaire. Dans le chat, « Collaboration · Qwen + Nano » demande une réponse à Qwen 4 puis envoie la question et la réponse à Nano pour relecture, sans outils ni historique supplémentaire. La vérification est ajoutée à la réponse enregistrée. Si Nano est indisponible, la réponse initiale reste accessible. Ce second avis peut contenir des erreurs et ne valide pas les effets des actions réalisées. Le chargement successif de deux modèles augmente le délai de réponse.

## Latence de la collaboration

Si Klody Core refuse la relecture pour manque de mémoire, le chat surveille brièvement la charge locale via `GET /healthz` pendant la pause prévue. Si une requête qui empêchait le chargement de Nano se termine, le chat peut réessayer plus tôt. Le nombre de tentatives reste inchangé. En l’absence de conflit détecté ou si la sonde ne répond pas, le délai habituel s’applique. Seul Klody Core décide de l’admission et du déchargement des modèles.

Pour le snapshot Nano équipé de poids MTP, le script de préparation de Klody Core propose `--mtp`. Cette option accélère aussi les appels directs à Nano. Elle garde le raisonnement élevé de la relecture, son contexte et son plafond de génération. Mesurer séparément le temps de démarrage et le débit, puis comparer les corrections sur les mêmes brouillons. Le temps total dépend aussi de la longueur des réponses et de la charge du Mac.

## Collaboration et études de cas sans outil

La sélection manuelle de Collaboration et certaines premières saisies en Auto peuvent préparer Qwen 4. Pour une analyse sans outils à trois critères, Klody UI envoie uniquement le signal `prepare_collaboration` une fois par session. Ce signal ne force aucun choix. Il peut être anticipé à tort ou arriver trop tard lors d’un collage. Le serveur limite les indices à un par minute et par connexion. Klody Core vérifie sous verrou que rien ne tourne et que la pression et les marges mémoire le permettent. L’ancienne passerelle ignore la préparation (HTTP 404). Le chat fonctionne dans les deux cas.

En Auto local, les huit dernières classifications validées sont réutilisables cinq minutes pour un texte et un modèle identiques. Seuls une empreinte, une échéance, le type et la difficulté sont conservés en mémoire. Un changement de modèle, un chargement ou une nouvelle session réinitialisent ce cache. La disponibilité des experts est réévaluée et la réponse est toujours régénérée.

Le chat reconnaît localement certaines analyses autonomes, dès le premier tour, en Auto ou Collaboration. Exemple de demande éligible.

> Sans outil, compare les risques, le coût et le plan de validation de ce cas fictif. Deux sites livrent chacun 90 colis par heure. Le trafic atteint 140 colis par heure et un site peut tomber en panne. Propose une solution en 5 phrases.

Pour une analyse générale, une consigne explicite sans outils, un cas autonome, une demande d’analyse et au moins trois critères sont nécessaires. La voie directe conserve la base locale et la conversation. Elle évite le chargement du modèle de classification et omet le contexte du dépôt, les compétences, la mémoire externe et les schémas d’outils. Les échanges déjà entamés, plans ouverts, questionnaires et choix individuels conservent le parcours habituel.

Pour une synthèse explicitement courte (4 à 8 phrases en chiffres, ou « en bref »), Qwen réserve deux phrases à Nano. Le nombre de phrases est une consigne. Aucune réponse n’est coupée à 30 secondes.

| Brouillon d’une étude autonome courte | Relecture locale de Nano |
|---|---|
| Jusqu’à 600 caractères inclus | Effort `low`, température nulle, budget de réflexion interne de 896 jetons avec oMLX |
| De 601 à 1 200 caractères | Effort `low` sans budget supplémentaire |
| Au-delà de 1 200 caractères | Effort `high` sans budget supplémentaire |

Pour les autres demandes, notamment avec outils ou historique, la relecture approfondie reste en vigueur. Les appels directs au modèle Expert conservent leurs réglages. La limite de 600 caractères est une précaution empirique pour les brouillons denses. La longueur ne garantit pas la simplicité du calcul.

La passerelle locale transmet `thinking_budget` à la racine du corps de requête oMLX. Il limite la phase de réflexion interne de Nano, sans réduire le plafond de génération de 8 192 jetons du profil court. Un moteur qui ignore le champ peut rester lent. Si le serveur refuse la requête (400 ou 422), si l’avis est vide ou s’il contient un appel d’outil, le chat refait une seule tentative sans ce budget. L’arrêt demandé est prioritaire. Les erreurs de transport ne déclenchent pas cette tentative. Les règles habituelles de reprise sur indisponibilité mémoire restent applicables.

Pour revenir aux consignes et réglages antérieurs, définir `THINKING_BUDGET_FORWARD=false` puis relancer l’API. Ce réglage global désactive aussi la transmission des budgets par type de tâche. Pour comparer deux profils, conserver les mêmes questions et brouillons, puis examiner les chiffres, les hypothèses et les erreurs introduites par la relecture. Distinguer le temps de chargement, la génération et le total du chat.

Mesurer depuis l’envoi jusqu’à l’événement `done`, vérifier les deux réponses en mémoire et compter séparément le temps entre la sélection manuelle et la fin de la préparation. Comparer les résultats chiffrés, les hypothèses, les risques et les conditions de validation sur des questions inédites.

## Banc numérique local

Lancer `python -m bench.collaboration /chemin/prive/essai.jsonl` sur un Core local libre. Utiliser un fichier neuf pour une nouvelle série. Réutiliser le même chemin reprend une série interrompue. Le fichier contient les sorties visibles, les temps et les compteurs. Les 50 brouillons sont produits en bloc puis relus par Nano pour éviter les permutations de modèles. Le score strict exige du JSON brut. Le score numérique accepte aussi un unique bloc Markdown. Cette mesure isolée ne donne ni la latence du chat ni la qualité des réponses ouvertes.

### Transition vers la relecture

Quand le chat local a choisi Collaboration en Auto ou manuellement, il ajoute
`X-Klody-Review: nano` à la requête visible de Qwen 4 sans outils. Le signal
ne contient aucun texte de la conversation. Klody Core peut alors préparer une
partie de Nano pendant la rédaction, si la mémoire le permet. Un ancien Core
ignore cet en-tête. Le second avis attend toujours la fin du brouillon et
conserve les mêmes consignes, le même contexte et les mêmes budgets.

### Capacité logistique à flux constant

En Collaboration, une étude fictive brève et autonome sans outil peut bénéficier
d’un calcul local avant la rédaction. Par exemple, « Sans outil, analyse ce cas
fictif. Trois lignes traitent chacune 80 palettes/h. La demande est de 210 palettes/h.
Une ligne est en panne pendant 3 h. Un renfort de 50 palettes/h coûte 32 €/h.
En 5 phrases maximum, évalue les risques, la capacité et le coût et propose un
plan de validation. »

Le calcul suppose une file initiale vide et des renforts disponibles dès le
début de l’incident. Il distingue la file accumulée sans intervention du débit
obtenu avec le minimum de renforts, arrondi à l’entier supérieur. Dans l’exemple,
150 palettes attendraient sans renfort. Un renfort coûte 96 € et laisse une
marge nulle. Il faut vérifier que les 630 palettes sont traitées en trois heures,
sans file à chaque relevé horaire.

La reconnaissance exige quatre données cohérentes et des formulations prises en
charge dans `agent/logistique.py`. Un débit collectif ambigu, des unités mixtes,
un renfort unique insuffisant ou une contrainte supplémentaire laissent la main
à l’analyse habituelle. Quand le calcul réussit, Qwen rédige directement à
température nulle, sans réflexion supplémentaire. Nano reçoit le bilan calculé,
l’énoncé et le brouillon pour les vérifier. Les limites de contexte et les budgets
de relecture restent inchangés. Le bilan ne s’applique qu’au tour courant.

### Plans de charge sur plusieurs heures

Dans une nouvelle conversation en Auto ou Collaboration, donner toutes les données
et préciser « Sans outil ». Exemple à essayer en une seule demande.

> Sans outil, analyse ce cas fictif. Trois quais traitent chacun 80 colis/h. Le flux est de 210 colis/h. Un quai tombe en panne pendant 4 h. File initiale de 40 colis. Chaque renfort traite 50 colis/h et coûte 35 €/h. Les renforts sont disponibles après 1 h. Maximum 2 renforts par heure. Objectif : file nulle à la fin des 4 h. Évalue la capacité, les risques et le coût minimal, propose un plan de validation chiffré.

Le plan mobilise successivement 0, 2, 2 et 1 renforts. Les cinq heures facturées
coûtent 175 €. La file atteint 90 colis avant de retomber à 40 puis à zéro.
Demander « File nulle à chaque heure » rend ce même cas impossible dès H1.
Le coût affiché dans ce cas correspond au plan de secours.

- Donner un flux constant ou une suite comme « Flux de 250 dossiers/h pendant
  2 h puis 210 dossiers/h pendant 2 h puis 280 dossiers/h pendant 1 h ». La
  somme des durées doit correspondre à l’horizon quand il est précisé.
- La panne ou l’absence débute en H1. Les ressources reviennent à leur débit
  initial après la durée indiquée. La file initiale est vide par défaut.
  Les renforts sont identiques, payés à l’heure et ajustables à chaque relevé.
  « Un renfort » limite leur nombre à un. « Chaque renfort » autorise plusieurs
  renforts, avec un plafond facultatif et une disponibilité immédiate par défaut.
- Pour une échéance finale, le calcul minimise d’abord la file restante, puis le
  coût. À coût égal, il place les renforts au plus tôt en gardant ceux nécessaires
  aux pointes suivantes. Pour un objectif horaire, il vide la file à chaque relevé
  si possible. La capacité inutilisée ne se reporte jamais.
- Le tableau donne les volumes par heure, la file après service et la file qui
  résulterait d’une absence de renfort. Le contrôle porte sur les fins d’heure.
  Une attente de quelques minutes entre deux relevés reste possible.
- Le calcul accepte jusqu’à 24 heures entières. Il exige un objectif explicite,
  des unités cohérentes et un énoncé entièrement reconnu. Avec ces données et une
  demande de calcul sans outil, les mentions « cas fictif » et « en 6 phrases »
  sont facultatives. En cas d’ambiguïté, de tarif variable, de pause ou de durée
  minimale de mobilisation, Klody conserve le traitement habituel.

Qwen reçoit le tableau et choisit le contrôle prioritaire entre file, débit et
présence des renforts. Le chat formule le conseil avec les valeurs calculées.
Un choix non reconnu donne le contrôle de file. Le tableau est joint au brouillon
avant le second avis. Nano reçoit l’énoncé original, le bilan et le brouillon.
Il reste en mémoire si Nano est indisponible. Le profil de relecture concise
s’applique au plan même quand le brouillon dépasse 600 caractères.
