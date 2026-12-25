"""Cas synthétiques. Les listes attendues ne sont jamais envoyées aux modèles."""

# (identifiant, énoncé, résultats dans l'ordre)
CASES = [
    ("code-01", """Python. a=[[0]]*3 ; b=a[:] ; b[0].append(2) ; a[1]=[7] ; b[2][0]=4.
Donne les sommes de chaque sous-liste de a puis de b.""", [6, 7, 6, 6, 6, 6]),
    ("code-02", """Python. Dans une fonction, f=[lambda x=i: x+i for i in range(4)].
Donne f[0](), f[1](), f[3](10) et la somme de g() pour g dans f.""", [3, 4, 13, 18]),
    ("code-03", """Cache LRU vide de capacité 3, chaque accès actualise la récence.
Accès 3,1,3,2,4,2,5,4,1,5. Donne nombre de succès puis contenu du plus ancien au plus récent.""", [4, 4, 1, 5]),
    ("code-04", """SQL, jointure par égalité sur k. A.k=[1,1,2,NULL,4] et B.k=[1,1,1,3,NULL,4].
Donne les cardinalités JOIN interne, LEFT JOIN, FULL OUTER JOIN et COUNT(B.k) sur le LEFT.""", [7, 9, 11, 7]),
    ("code-05", """DAG avec parallélisme illimité. Durées A=4 B=7 C=3 D=6 E=2 F=5.
C et D après A, E après B et C, F après D et E. Donne fins au plus tôt de E et F,
puis fin de F si D prend 2 de moins.""", [9, 15, 14]),
    ("code-06", """Python. a=list(range(11)) ; a[2:8:2]=[20,40,60] ; del a[3:6].
Donne a[-2], len(a), sum(a[1::2]) et sum(a[::-3]).""", [9, 8, 79, 18]),
    ("code-07", """Deux transactions en isolation snapshot lisent initialement x=1,y=1.
T1 écrit x=0 si y=1. T2 écrit y=0 si x=1. Les deux lisent avant les écritures.
Pas de conflit lecture-écriture, seule une écriture concurrente de la même clé bloque.
Donne le nombre de commits, x, y, puis x+y si exécutées en série T1 puis T2.""", [2, 0, 0, 1]),
    ("code-08", """Un appel dure 150 ms à chaque tentative. Trois échecs puis succès.
Attentes exponentielles après chaque échec, première 80 ms, facteur 2, plafond 250 ms.
Donne instants de début des 2e, 3e et 4e appels puis fin en ms, origine 0.""", [230, 540, 940, 1090]),
    ("code-09", """Binaire non signé sur 8 bits. x=0xB6, y=0x4D. Donne en décimal x XOR y,
rotation circulaire gauche de x de 3 bits et (x+y) modulo 256.""", [251, 181, 3]),
    ("code-10", """Python. s='ababaabbaba'. Donne s.count('aba'), le nombre d'occurrences
avec chevauchements, s.rfind('aba') puis len(s.replace('aba','X')).""", [2, 3, 8, 7]),
    ("code-11", """Un tampon circulaire de longueur 5 écrase la valeur la plus ancienne.
Écrire 1 à 7, lire et retirer 2 valeurs, écrire 8 à 11. Donne le total écrasé,
puis les valeurs encore disponibles dans l'ordre FIFO.""", [4, 7, 8, 9, 10, 11]),
    ("code-12", """Paquets de 4096 octets, en-tête de 96 octets par paquet. Chaque enregistrement
de 450 octets doit tenir en entier dans un paquet. Pour 130 enregistrements,
donne le nombre minimal de paquets, la charge utile du dernier en remplissant les premiers,
et les octets de données inutilisés au total hors en-têtes.""", [17, 900, 9500]),
    ("code-13", """Python. d=dict.fromkeys('abc',[]) ; d['b'] += [2] ; d['a']=d['a']+[4] ;
d['c'].append(5). Donne les sommes associées à a,b,c puis le nombre de listes distinctes par identité.""", [6, 7, 7, 2]),

    ("log-01", """Huit réplicas à 100 demandes/s, trafic 650, deux pannes. Donne capacité résiduelle,
déficit par seconde, minimum de réplicas actifs et total initial minimal pour tolérer deux pannes.""", [600, 50, 7, 9]),
    ("log-02", """Deux quais de 90 colis/h pour 140 colis/h, un quai perdu 4 h.
Le renfort ajoute 60 colis/h par heure entière à 45 €. Sans aucun retard, donne le déficit horaire
sans renfort, le manque cumulé sans renfort, les heures de renfort et le coût.""", [50, 200, 4, 180]),
    ("log-03", """Stock de 18. Applique une fois chaque identifiant y compris les rejets.
Refuse un débit qui rend le stock négatif. a -12, b +3, b +3, c -10, d +8, e -11, c +4, f -7.
Donne stock final, nombre de rejets hors doublons et doublons ignorés.""", [6, 2, 2]),
    ("log-04", """Exactement 59 pièces en lots de 12 pour 70 € et de 7 pour 40 €.
Donne nombres de lots de 12 puis de 7 et dépense minimale en euros.""", [2, 5, 340]),
    ("log-05", """A annonce 124 colis, B 87 dont 3 retours à exclure, C 15 déjà inclus dans A, D absent.
Donne le total confirmé, le nombre de retours exclus et 1 si le total définitif est connu, 0 sinon.""", [208, 3, 0]),
    ("log-06", """Un fourgon de 850 kg et 10 m³ transporte des caisses de 42 kg et 0,65 m³.
Donne maximum de caisses par voyage, voyages minimaux pour 92 caisses et poids du dernier
chargement en kg si les premiers sont pleins.""", [15, 7, 84]),
    ("log-07", """Stock 310, demande de 48 par jour du lundi au vendredi. Arrivée de 90 mercredi matin.
Réserve minimale de 100 en fin de journée. Donne stock mardi soir, mercredi soir, vendredi soir,
puis quantité à ajouter pour servir aussi lundi suivant en conservant la réserve.""", [214, 256, 160, 0]),
    ("log-08", """Une ligne fait 120 colis/h de 8 h à 11 h sauf pause 9 h 15–9 h 35.
Pendant ces 3 h, 100 colis/h arrivent en continu, avec 40 colis déjà en attente à 8 h.
Donne production effective, file à 11 h et minutes pour la vider ensuite sans nouvelles arrivées.""", [320, 20, 10]),
    ("log-09", """Sur 1 200 colis, 8 % passent au contrôle ; un quart des contrôlés sont refusés,
puis un tiers des refusés est finalement accepté. Donne contrôlés, refus définitifs et acceptés totaux.""", [96, 16, 1184]),
    ("log-10", """A charge 36 palettes en 90 minutes et B en 120. Ils commencent ensemble.
B s'arrête après 40 minutes, A continue seul. Pour 60 palettes, donne production totale à 40 min,
minutes restantes et durée totale en minutes.""", [28, 80, 120]),
    ("log-11", """Transport A coûte 125 € plus 2 €/colis, B coûte 65 € plus 3 €/colis.
Donne volume où les prix sont égaux, premier volume entier où A est moins cher et économie de A pour 145 colis.""", [60, 61, 85]),
    ("log-12", """Camion à 22 h 40 UTC, trajet 3 h 35, pause 45 min puis déchargement 20 min.
Destination UTC+2 sans changement d'heure. Donne décalage en jours depuis la date UTC du départ,
heure et minute locales de fin.""", [1, 5, 20]),
    ("log-13", """Entrepôt de 16 allées, 18 travées par allée, 4 niveaux et 2 places par travée par niveau.
Deux allées fermées. On garde 10 % des places ouvertes libres, arrondi supérieur pour la réserve.
Donne places ouvertes, réserve, puis remplissage maximal.""", [2016, 202, 1814]),

    ("audio-01", """À 48 kHz, intervalles en échantillons [0,96000), [72000,144000), [192000,216000).
Donne en ms durée de l'union, du chevauchement et des trous internes.""", [3500, 500, 1000]),
    ("audio-02", """MIDI à 960 PPQ. Tempo 120 BPM de 0 à 3840 ticks puis 90 BPM.
Pour une note de 2880 à 6720, donne début, fin et durée en ms.""", [1500, 4000, 2500]),
    ("audio-03", """WAV PCM stéréo 24 bits à 48 kHz, durée 2 min 30. En-tête 44 octets.
Donne trames temporelles, octets par trame et taille totale du fichier en octets.""", [7200000, 6, 43200044]),
    ("audio-04", """10 clips de 8 secondes se recouvrent chacun de 250 ms avec le suivant.
Donne recouvrement total en ms, durée finale en ms et trames finales à 48 kHz.""", [2250, 77750, 3732000]),
    ("audio-05", """À 120 BPM et 480 PPQ, deux croches en swing 60/40 occupent une noire.
Donne longueur de la première en ticks, de la seconde en ticks, retard du deuxième départ en ms
par rapport au jeu droit.""", [288, 192, 50]),
    ("audio-06", """Un signal mono est divisé en branches parallèles. A ajoute 256 puis 512 échantillons
et B en ajoute 1024. Après le mixage, le bus ajoute 128. Donne compensation pour A, pour B
et latence totale compensée en échantillons.""", [256, 0, 1152]),
    ("audio-07", """Séquence à 100 BPM constants à la noire. 4 mesures en 7/8 puis 3 en 4/4.
Donne nombre total de croches, durée en ms, puis nombre total de ticks à 480 PPQ.""", [52, 15600, 12480]),
    ("audio-08", """Un extrait de 441000 trames à 44,1 kHz est rééchantillonné à 48 kHz à durée constante,
puis joué 25 % plus vite sans autre traitement. Donne trames après conversion, durée finale en ms,
et fréquence finale en Hz d'une sinusoïde initiale à 440 Hz.""", [480000, 8000, 550]),
    ("audio-09", """STFT non centrée sans remplissage, fenêtre de 2048 et pas de 512 sur 48000 échantillons.
Donne nombre de fenêtres complètes, index de début de la dernière et nombre d'échantillons finaux inutilisés.""", [90, 45568, 384]),
    ("audio-10", """Trois prises de 18 secondes sont insérées aux temps 0, 12 et 15 secondes.
Donne en secondes l'union, le temps avec exactement deux prises et celui avec trois prises actives.""", [33, 15, 3]),
    ("audio-11", """Une boucle de 4 mesures de 4/4 à 120 BPM est répétée 5 fois.
On exporte à 48 kHz, avec un seul décompte initial de 2 noires et une seule queue finale de 3 s.
Donne durée musicale en ms, durée export en ms et trames exportées.""", [40000, 44000, 2112000]),
    ("audio-12", """À 48 kHz on aligne un signal retardé de 12,5 ms puis on le décale volontairement de
3 ms en avance par rapport à la référence. Donne retard initial, avance voulue et déplacement total
vers la gauche en échantillons.""", [600, 144, 744]),

    ("raison-01", """Une tâche a progressé de 20 % puis régressé de 20 % de sa nouvelle valeur.
Partant de 250, donne valeur intermédiaire, valeur finale et baisse nette en pourcentage entier.""", [300, 240, 4]),
    ("raison-02", """Trois équipes tournent tous les 12, 18 et 30 jours. Elles se réunissent au jour 0.
Donne premier jour commun strictement positif, nombre de réunions communes de J1 à J365,
et jours de J365 à la réunion suivante.""", [180, 2, 175]),
    ("raison-03", """Dans un groupe de 80, 46 parlent A, 37 parlent B, 15 ne parlent ni A ni B.
Donne effectifs des deux langues à la fois, seulement A, seulement B.""", [18, 28, 19]),
    ("raison-04", """Un train part à 8 h à 60 km/h, un autre à 9 h à 90 km/h sur la même voie virtuelle,
même sens et origine. Donne heure entière de rattrapage, distance en km et durée en minutes du premier trajet.""", [11, 180, 180]),
    ("raison-05", """Un rectangle a un périmètre de 70 m. Sa longueur dépasse sa largeur de 9 m.
Donne largeur, longueur et aire perdue en retirant une bordure intérieure de 1 m sur les quatre côtés.""", [13, 22, 66]),
    ("raison-06", """A réalise un ouvrage en 6 h seul, B en 3 h seul. A travaille seul une heure puis B
le rejoint jusqu'à la fin. Donne durée commune en minutes, durée totale en minutes et part réalisée par B
en neuvièmes de l'ouvrage.""", [100, 160, 5]),
    ("raison-07", """Somme de trois entiers positifs consécutifs égale à 72.
Donne l'entier central, le produit des extrêmes et la somme de leurs trois carrés.""", [24, 575, 1730]),
    ("raison-08", """On range A B C D E. A avant B, B avant C, D juste avant A, E en troisième position.
Donne les positions de A,B,C,D,E à partir de 1.""", [2, 4, 5, 1, 3]),
    ("raison-09", """Un jeton avance de 7 cases sur un cercle numéroté de 0 à 19. Il part de 3.
Donne sa position après 17 déplacements, le nombre de déplacements positifs avant le premier retour à 3,
et le nombre de passages de 19 à 0 pendant les 17 premiers déplacements.""", [2, 20, 6]),
    ("raison-10", """Un prix augmente de 25 %, puis une remise de 12 % est appliquée. Le prix final est 330 €.
Donne prix initial, prix avant remise et hausse nette en pourcentage.""", [300, 375, 10]),
    ("raison-11", """On remplit un réservoir de 600 L déjà rempli au quart, en ajoutant 25 L/min.
Après 6 min une fuite de 10 L/min commence. Donne volume après 6 min, durée restante en min et durée totale.""", [300, 20, 26]),
    ("raison-12", """Parmi les entiers de 1 à 100 inclus, donne le nombre de multiples de 4,
de multiples de 6 et de multiples de 4 ou 6 mais pas des deux.""", [25, 16, 25]),
]
