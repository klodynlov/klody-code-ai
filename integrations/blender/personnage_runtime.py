"""Exécuté DANS Blender : personnage humain articulé et aperçu vérifié.

Vécu le 2026-12-13 : « avec l'aide de Blender crée moi un homme en 3D ». Le
modèle a écrit son propre script (15 primitives fusionnées, caméra posée sans
orientation, cube par défaut laissé au milieu), a rendu une image ENTIÈREMENT
grise, puis a annoncé « voici l'homme 3D ». Deux défauts, deux réponses :

- la forme ne dépend plus du script improvisé : `create_human_figure` construit
  un personnage aux proportions fixes, pièce par pièce, articulé ;
- l'image est JUGÉE : `render_preview` cadre lui-même les objets, rend sur fond
  transparent et compte les pixels couverts. Une image où rien n'apparaît rend
  `status: "vide"`, jamais un succès.

API de données et bmesh uniquement pour la construction : aucun `bpy.ops` ne
dépend de l'éditeur actif. Seul le rendu passe par `bpy.ops.render`.
"""
import math
import tempfile
from pathlib import Path

import bmesh
import bpy
import json
from mathutils import Matrix, Vector

_CLE = 'klody_personnage'
_HAUTEUR_REF = 1.80
# Sous ce taux de pixels couverts, l'image est dite vide. Le personnage cadré
# en couvre ~20 % ; l'incident en couvrait 0.
_COUVERTURE_MIN = 0.005
_ECART_MIN = 0.6    # deux personnages plus proches que ça se traversent
_PAS_DE_COTE = 1.2
_CADRAGE_OK = ('Objets entiers et centrés, cadrés au plus serré. couverture_pct est une surface : '
               'une silhouette debout en remplit 10 à 25 %, c\'est le cadrage CORRECT. '
               'Ne pas recadrer, déplacer la caméra ni changer l\'échelle.')
# Origine monde de chaque pièce pendant la construction (nom d'objet → Vector).
_ORIGINES = {}

_TEINTES = {
    'Peau': (0.80, 0.58, 0.45),
    'Haut': (0.13, 0.33, 0.62),
    'Pantalon': (0.10, 0.12, 0.18),
    'Chaussures': (0.04, 0.04, 0.045),
    'Cheveux': (0.07, 0.045, 0.03),
    'Oeil': (0.92, 0.92, 0.90),
    'Sombre': (0.02, 0.02, 0.02),
    'Levres': (0.55, 0.25, 0.22),
}
_GABARITS = {
    # demi-largeurs d'épaules et de hanches, mètres, pour 1,80 m.
    'homme': {'epaule': 0.185, 'hanche': 0.092, 'taille': 0.140, 'buste': 0.170, 'bassin': 0.160},
    'femme': {'epaule': 0.165, 'hanche': 0.102, 'taille': 0.120, 'buste': 0.150, 'bassin': 0.175},
}


def _materiau(nom, teinte):
    mat = bpy.data.materials.get(f'Klody_{nom}')
    if mat is None:
        mat = bpy.data.materials.new(f'Klody_{nom}')
        mat.diffuse_color = (*teinte, 1.0)
        if mat.node_tree is None:
            mat.use_nodes = True
        for node in mat.node_tree.nodes:
            if node.type == 'BSDF_PRINCIPLED':
                node.inputs['Base Color'].default_value = (*teinte, 1.0)
                node.inputs['Roughness'].default_value = 0.65
    return mat


class _Piece:
    """Une pièce du corps : un maillage, son origine posée sur l'articulation."""

    def __init__(self, nom, origine):
        self.nom, self.origine = nom, Vector(origine)
        self.bm = bmesh.new()
        self.mats = []

    def _indice(self, mat):
        if mat not in self.mats:
            self.mats.append(mat)
        return self.mats.index(mat)

    def _marquer(self, sommets, mat):
        # Par les sommets RENDUS par l'opérateur : les indices de faces ne disent
        # pas lesquelles sont neuves (vu le 2026-12-13 : cheveux à moitié blancs).
        indice = self._indice(mat)
        for face in {f for v in sommets if v.is_valid for f in v.link_faces}:
            face.material_index = indice
            face.smooth = True

    def boule(self, centre, rayons, mat, garder=None):
        rx, ry, rz = rayons if not isinstance(rayons, (int, float)) else (rayons,) * 3
        matrice = Matrix.Translation(Vector(centre) - self.origine) @ Matrix.Diagonal((rx, ry, rz, 1.0))
        creation = bmesh.ops.create_uvsphere(self.bm, u_segments=24, v_segments=14, radius=1.0)
        sommets = creation['verts']
        if garder is not None:
            bmesh.ops.delete(self.bm, geom=[v for v in sommets if not garder(v.co)], context='VERTS')
            sommets = [v for v in sommets if v.is_valid]
        bmesh.ops.transform(self.bm, matrix=matrice, verts=sommets)
        self._marquer(sommets, mat)

    def troncon(self, a, b, r1, r2, mat, aplati=1.0):
        """Tronc de cône de `a` (rayon r1) à `b` (rayon r2) ; `aplati` écrase la profondeur."""
        a, b = Vector(a), Vector(b)
        axe = b - a
        rotation = axe.to_track_quat('Z', 'Y').to_matrix().to_4x4()
        matrice = (Matrix.Translation((a + b) / 2 - self.origine) @ rotation
                   @ Matrix.Diagonal((1.0, aplati, 1.0, 1.0)))
        # Sans bouchons : lissés avec les flancs, ils assombrissaient chaque extrémité ;
        # une boule d'articulation ferme toujours le tronçon.
        creation = bmesh.ops.create_cone(self.bm, cap_ends=False, segments=24, radius1=r1,
                                         radius2=r2, depth=axe.length, matrix=matrice)
        self._marquer(creation['verts'], mat)

    def objet(self, collection, parent):
        bmesh.ops.recalc_face_normals(self.bm, faces=self.bm.faces[:])
        maillage = bpy.data.meshes.new(self.nom)
        self.bm.to_mesh(maillage)
        self.bm.free()
        for mat in self.mats:
            maillage.materials.append(mat)
        obj = bpy.data.objects.new(self.nom, maillage)
        collection.objects.link(obj)
        obj.parent = parent
        # Aucune rotation dans la hiérarchie : la position locale est une différence.
        obj.location = self.origine - _ORIGINES[parent.name]
        _ORIGINES[obj.name] = self.origine
        return obj


def _cube_par_defaut(scene):
    """Le cube du fichier de démarrage, et lui seul : fichier jamais enregistré, cube intact."""
    cube = scene.objects.get('Cube')
    if (bpy.data.filepath or cube is None or cube.type != 'MESH' or len(cube.data.vertices) != 8
            or cube.location.length > 1e-6 or cube.children or cube.modifiers):
        return None
    return cube


def _descendants(obj):
    yield obj
    for enfant in obj.children:
        yield from _descendants(enfant)


def create_human_figure(name='', gender='homme', height_m=0.0, style='sculpte',
                        age_years=0.0, muscle=0.7, weight=0.5, rig=False,
                        dressed=False, outfit='', skin='', hair='', clothes=None,
                        full_anatomy=False, location_x=0.0, location_y=0.0, replace=False,
                        preview=True, output_path='', library_blend=''):
    """Build a human figure (sculpted body or articulated mannequin), frame it, render it, judge the image."""
    demande_genre = gender.strip().casefold()
    style = style.strip().casefold()
    if demande_genre not in _GENRES:
        raise ValueError(f"gender doit valoir 'homme', 'femme', 'enfant', 'garçon' ou 'fille', "
                         f"reçu {gender!r}")
    gender, age_du_genre = _GENRES[demande_genre]
    # 0 = « non précisé » : l'âge suit le genre demandé, la taille suit l'âge.
    # Vécu le 2026-12-16 : « un enfant en 3D » ⇒ age_years=8 et la taille par
    # défaut de l'adulte, soit un enfant de 1,80 m.
    if not age_years:
        age_years = age_du_genre
    if style not in _ORDRE_DES_STYLES:
        raise ValueError(f"style doit valoir 'sculpte', 'modulable' ou 'articule', reçu {style!r}")
    if not 1.0 <= age_years <= 90.0:
        raise ValueError('age_years doit être entre 1 et 90')
    if not (0.0 <= muscle <= 1.0 and 0.0 <= weight <= 1.0):
        raise ValueError('muscle et weight vont de 0.0 à 1.0')
    if height_m and not 0.3 <= height_m <= 3.0:
        raise ValueError('height_m doit être entre 0.3 et 3.0 mètres (0 = taille de l\'âge)')
    if not height_m:
        height_m = _taille_de_l_age(age_years, gender)
    mineur = age_years < _MAJORITE
    notes_mineur = []
    if mineur:
        # Un mineur est TOUJOURS habillé et n'a jamais d'anatomie détaillée : règle
        # du code, pas de la consigne. Le corps sculpté est un corps d'homme adulte.
        if full_anatomy:
            notes_mineur.append('full_anatomy refusé')
        if clothes:
            notes_mineur.append('clothes ignoré : tenue complète imposée')
        if style == 'sculpte':
            style = 'modulable'
        full_anatomy, dressed, clothes = False, True, []
        tenue_mineur = _TENUE_MINEUR.get(outfit.strip().casefold(), 'decontracte')
        if outfit.strip() and tenue_mineur != outfit.strip().casefold():
            notes_mineur.append(f'outfit {outfit.strip()!r} remplacé par {tenue_mineur!r}, tenue couvrante')
        outfit = tenue_mineur
        if muscle > _MUSCLE_MAX_MINEUR:
            muscle = _MUSCLE_MAX_MINEUR
    # Sans nom : celui du genre demandé. Vécu : une femme créée sous le nom « Homme ».
    name = name.strip() or demande_genre.capitalize()
    scene = bpy.context.scene
    existant = bpy.data.objects.get(name)
    deja_present = False
    reconstruit = False
    demande = json.dumps([gender, round(height_m, 3), style, age_years, muscle, weight, bool(rig),
                          bool(dressed), outfit.strip().casefold(), skin.strip(), hair.strip(),
                          list(clothes or ()), bool(full_anatomy)], ensure_ascii=False)
    if existant is not None:
        if not existant.get(_CLE):
            raise ValueError(f'Un objet {name!r} existe déjà et n\'est pas un personnage Klody : '
                             'choisir un autre name.')
        # Vécu : rappelé avec une autre tenue sous le même nom, l'outil rendait l'ancien
        # personnage avec « ok ». Une demande DIFFÉRENTE le reconstruit ; identique, non.
        if not replace and existant.get('klody_demande', demande) != demande:
            replace = reconstruit = True
        if replace:
            for obj in list(_descendants(existant))[::-1]:
                bpy.data.objects.remove(obj, do_unlink=True)
            existant = None
        else:
            # Un appel rejoué après un délai dépassé ne duplique pas le personnage.
            deja_present = True
    cube_retire = False
    decale = False
    if existant is None:
        cube = _cube_par_defaut(scene)
        if cube is not None:
            bpy.data.objects.remove(cube, do_unlink=True)
            cube_retire = True
        position = Vector((location_x, location_y, 0.0))
        # Vécu : deux demandes de suite posaient le second personnage DANS le premier.
        occupees = [o.location for o in scene.objects if o.get(_CLE) and o.parent is None]
        while any((position - autre).length < _ECART_MIN for autre in occupees):
            position.x += _PAS_DE_COTE
            decale = True
        # Le style demandé d'abord, puis le suivant : chaque renoncement est NOMMÉ.
        renoncements = []
        ordre = _ORDRE_DES_STYLES[style]
        outfit = outfit.strip().casefold()
        if outfit and outfit not in _TENUES:
            raise ValueError(f'outfit doit valoir {sorted(_TENUES)} ou rester vide, reçu {outfit!r}')
        tenue_voulue = bool(dressed or outfit or skin.strip() or hair.strip() or clothes)
        if tenue_voulue and style == 'sculpte':
            # Peau, cheveux et vêtements n'existent que pour le corps MPFB.
            renoncements.append('style sculpte sans peau ni vêtements')
            ordre = _ORDRE_DES_STYLES['modulable']
        for essai in ordre:
            try:
                if essai == 'sculpte':
                    if gender != 'homme':
                        raise LookupError('le corps sculpté Z-Anatomy n\'existe qu\'en homme')
                    existant = _corps_sculpte(scene, name, height_m, position, full_anatomy, library_blend)
                elif essai == 'modulable':
                    tenue = _tenue_mpfb(gender, age_years, dressed, outfit, skin, hair, clothes) \
                        if tenue_voulue else None
                    existant = _corps_modulable(scene, name, gender, height_m, position,
                                                age_years, muscle, weight, rig, tenue)
                else:
                    if mineur:
                        raise LookupError('pas de mannequin géométrique à proportions d\'enfant')
                    existant = _construire(scene, name, gender, height_m, position)
                existant['klody_style'] = essai
                break
            except LookupError as ex:
                renoncements.append(f'style {essai} indisponible ({ex})')
        if existant is None:
            # Un mineur ne se rabat ni sur un corps nu ni sur un gabarit d'adulte.
            raise ValueError('Personnage non créé : ' + ' ; '.join(renoncements))
        existant['klody_demande'] = demande
        if mineur:
            existant['klody_mineur'] = ('Personnage mineur : toujours habillé, sans anatomie détaillée'
                                        + (f" ({' ; '.join(notes_mineur)})" if notes_mineur else '') + '.')
        elif existant['klody_style'] == 'sculpte':
            existant['klody_anatomie'] = (
                'complète (plaque urogénitale comprise)' if full_anatomy else
                'neutre, sans organes génitaux : mannequin. Anatomie complète sur demande '
                'de l\'utilisateur : full_anatomy=true (homme adulte, style sculpte).')
        elif full_anatomy:
            existant['klody_anatomie'] = ('full_anatomy sans effet : le corps modulable est neutre. '
                                          'L\'anatomie complète n\'existe qu\'en style sculpte, homme adulte.')
        if renoncements:
            existant['klody_repli'] = ' ; '.join(renoncements) + f" : style {existant['klody_style']} construit."
    pieces = sorted(o.name for o in _descendants(existant) if o.type == 'MESH')
    resultat = {
        'status': 'ok', 'personnage': existant.name, 'deja_present': deja_present,
        'reconstruit': reconstruit,
        'position': [round(c, 2) for c in existant.location[:2]],
        'style': existant.get('klody_style', 'articule'),
        'genre': existant.get('klody_genre', gender),
        'hauteur_m': round(existant.get('klody_hauteur_m', height_m), 3),
        'pieces': pieces, 'cube_par_defaut_retire': cube_retire,
    }
    if resultat['style'] == 'sculpte':
        resultat['source'] = 'Surface du corps Z-Anatomy (CC BY-SA 4.0), un seul maillage lissé.'
    elif resultat['style'] == 'modulable':
        resultat['source'] = 'Corps MPFB / MakeHuman (maillage de base CC0), morphologie réglable.'
        resultat['morphologie'] = {c: round(existant.get(f'klody_{c}', 0.0), 2)
                                   for c in ('age_years', 'muscle', 'weight')}
        if existant.get('klody_tenue'):
            resultat['tenue'] = json.loads(existant['klody_tenue'])
            resultat['source'] += ' Peau, cheveux et vêtements : packs MakeHuman (CC0).'
        squelette = existant if existant.type == 'ARMATURE' else None
        resultat['squelette'] = (
            f'{squelette.name} ({len(squelette.data.bones)} os) : poser par ses pose.bones.'
            if squelette else 'aucun (rig=true avec replace=true pour pouvoir le poser)')
    else:
        resultat['articulations'] = ('Chaque pièce pivote autour de son origine '
                                     '(épaule, coude, hanche, genou…).')
    for cle in ('mineur', 'anatomie'):
        if existant.get(f'klody_{cle}'):
            resultat[cle] = existant[f'klody_{cle}']
    if decale:
        resultat['decale'] = 'Emplacement déjà occupé par un autre personnage : posé à côté.'
    if existant.get('klody_repli'):
        resultat['repli'] = existant['klody_repli']
    resultat['vues_3d_cadrees'] = _montrer_dans_la_vue(existant)
    if preview:
        apercu = render_preview(output_path=output_path, object_names=[existant.name])
        resultat['apercu'] = apercu
        if apercu['status'] != 'ok':
            resultat['status'] = apercu['status']
            resultat['message'] = apercu['message']
        else:
            resultat['message'] = (
                f"Personnage {existant.name!r} créé (style {resultat['style']}, "
                f"{len(pieces)} pièce(s)) et VU dans l'aperçu "
                f"{apercu['fichier']}, entier et cadré au plus serré. "
                "Donner ce chemin à l'utilisateur. C'est terminé : l'aperçu est fait et vérifié, "
                "ne pas refaire de rendu ni déplacer la caméra sans demande.")
    return resultat


# Genre demandé → (corps, âge par défaut). « enfant » sans précision : un garçon de 8 ans.
_GENRES = {'homme': ('homme', 25.0), 'femme': ('femme', 25.0), 'enfant': ('homme', 8.0),
           'garçon': ('homme', 8.0), 'garcon': ('homme', 8.0), 'fille': ('femme', 8.0)}
_MAJORITE = 18.0
_MUSCLE_MAX_MINEUR = 0.4
# Tenues d'un mineur : les seules vues à l'image couvrant tout le corps. « sport »
# (haut court) et « travail » (short) de la fille laissaient ventre ou cuisses nus.
_TENUE_MINEUR = {'decontracte': 'decontracte', 'costume': 'costume'}
# Taille moyenne par âge, mètres (courbes de croissance OMS arrondies) : (âge, garçon, fille).
_TAILLES = ((1, 0.75, 0.74), (2, 0.87, 0.86), (4, 1.03, 1.02), (6, 1.16, 1.15), (8, 1.28, 1.27),
            (10, 1.38, 1.38), (12, 1.49, 1.51), (14, 1.63, 1.60), (16, 1.73, 1.63), (18, 1.80, 1.80))


def _taille_de_l_age(annees, gender):
    """Taille d'un âge, interpolée ; l'adulte garde 1,80 m, la valeur de toujours de l'outil."""
    colonne = 1 if gender == 'homme' else 2
    if annees >= _TAILLES[-1][0]:
        return _HAUTEUR_REF
    for bas, haut in zip(_TAILLES, _TAILLES[1:]):
        if annees <= haut[0]:
            part = (annees - bas[0]) / (haut[0] - bas[0])
            return round(bas[colonne] + part * (haut[colonne] - bas[colonne]), 3)
    return _HAUTEUR_REF


_ORDRE_DES_STYLES = {
    'sculpte': ('sculpte', 'modulable', 'articule'),
    'modulable': ('modulable', 'articule'),
    'articule': ('articule',),
}
_MODULE_MPFB = 'bl_ext.blender_org.mpfb'


def _services_mpfb():
    """Les services de l'extension MPFB, activée au besoin. LookupError si elle manque."""
    import importlib

    def charger():
        return (importlib.import_module(f'{_MODULE_MPFB}.services.humanservice').HumanService,
                importlib.import_module(f'{_MODULE_MPFB}.services.targetservice').TargetService)

    try:
        return charger()
    except Exception:  # installée après le démarrage de Blender : l'activer, puis réessayer
        try:
            bpy.ops.preferences.addon_enable(module=_MODULE_MPFB)
            return charger()
        except Exception as ex:
            raise LookupError(f'extension MPFB absente ou inactive ({type(ex).__name__})') from ex


def _age_mpfb(annees):
    """Âge en années → curseur 0-1 de MakeHuman (1 an = 0 ; 10 ans = 0,1875 ; 25 ans = 0,5 ; 90 ans = 1)."""
    if annees < 10:
        return 0.1875 * (annees - 1) / 9
    if annees < 25:
        return 0.1875 + 0.3125 * (annees - 10) / 15
    return 0.5 + 0.5 * (annees - 25) / 65


def _hauteur_visible(obj):
    evalue = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    zs = [(evalue.matrix_world @ v.co).z for v in evalue.data.vertices]
    return max(zs) - min(zs)


_RAYONS_MPFB = {'skins': 'mhmat', 'hair': 'mhclo', 'clothes': 'mhclo', 'eyes': 'mhclo',
                'eyebrows': 'mhclo', 'eyelashes': 'mhclo'}
# Tenue par défaut de dressed=true, par genre : (cheveux, vêtements). Vérifiée à l'image.
_CHEVEUX_PAR_DEFAUT = {'homme': 'short02', 'femme': 'ponytail01'}
# Tenues complètes nommées en clair. Vécu au tour réel : « en costume » rendait sweat et
# jean, le modèle ayant passé dressed=true sans choisir de vêtement.
_TENUES = {
    'decontracte': {'homme': ('male_casualsuit02', 'shoes02'), 'femme': ('female_casualsuit01', 'shoes04')},
    'costume': {'homme': ('male_elegantsuit01', 'shoes01'), 'femme': ('female_elegantsuit01', 'shoes04')},
    'sport': {'homme': ('male_casualsuit04', 'shoes02'), 'femme': ('female_sportsuit01', 'shoes02')},
    'travail': {'homme': ('male_worksuit01', 'shoes02'), 'femme': ('female_casualsuit02', 'shoes04')},
}


def _catalogue_mpfb(rayon):
    """{nom: fichier} des assets installés d'un rayon (packs MakeHuman compris)."""
    import importlib

    _services_mpfb()
    assets = importlib.import_module(f'{_MODULE_MPFB}.services.assetservice').AssetService
    extension = _RAYONS_MPFB[rayon]
    trouves = {}
    for racine in assets.get_asset_roots(rayon):
        for fichier in sorted(Path(racine).rglob(f'*.{extension}')):
            trouves.setdefault(fichier.stem, str(fichier))
    return trouves


def _choisir(rayon, demande):
    """Le (nom, fichier) d'un asset demandé : nom exact, sinon seul nom qui commence par lui ou le contient."""
    import difflib

    catalogue = _catalogue_mpfb(rayon)
    if not catalogue:
        raise LookupError(f'aucun asset « {rayon} » : packs MakeHuman non installés')
    cle = '_'.join(demande.strip().casefold().split())
    if cle in catalogue:
        return cle, catalogue[cle]
    contenant = [n for n in catalogue if cle in n]
    # Le début du nom d'abord : « male_… » est aussi contenu dans « female_… ».
    for candidats in ([n for n in contenant if n.startswith(cle)], contenant):
        if len(candidats) == 1:
            return candidats[0], catalogue[candidats[0]]
    proches = contenant[:12] or difflib.get_close_matches(cle, catalogue, 8, 0.4)
    raise ValueError(f'{rayon} {demande!r} introuvable ou ambigu. Proches : {proches}. '
                     'list_human_assets donne tous les noms.')


def _tenue_mpfb(gender, age_years, dressed, outfit, skin, hair, clothes):
    """Résout peau, cheveux et vêtements AVANT de créer le corps : un nom faux ne laisse rien."""
    sexe = 'male' if gender == 'homme' else 'female'
    age = 'young' if age_years < 40 else 'middleage' if age_years < 65 else 'old'
    # Sans peau nommée : celle de l'âge et du genre. Le type est à choisir par `skin`.
    peau = _choisir('skins', skin if skin.strip() else f'{age}_caucasian_{sexe}')
    habille = dressed or bool(outfit)
    cheveux_defaut = _CHEVEUX_PAR_DEFAUT[gender]
    vetements_defaut = _TENUES[outfit or 'decontracte'][gender]
    pieces = [('Eyes', _choisir('eyes', 'low-poly')), ('Eyebrows', _choisir('eyebrows', 'eyebrow001')),
              ('Eyelashes', _choisir('eyelashes', 'eyelashes01'))]
    cheveux = hair.strip() or (cheveux_defaut if habille else '')
    if cheveux:
        pieces.append(('Hair', _choisir('hair', cheveux)))
        cheveux = pieces[-1][1][0]
    vetements = []
    for demande in (clothes or (vetements_defaut if habille else ())):
        pieces.append(('Clothes', _choisir('clothes', demande)))
        vetements.append(pieces[-1][1][0])
    return {'peau': peau, 'cheveux': cheveux, 'vetements': vetements, 'pieces': pieces}


def list_human_assets():
    """Names of the installed MPFB skins, hair and clothes."""
    try:
        rayons = {r: sorted(_catalogue_mpfb(r)) for r in ('skins', 'hair', 'clothes')}
    except LookupError as ex:
        return {'status': 'indisponible', 'message': f'{ex} : seul le corps sans tenue est possible.'}
    if not any(rayons.values()):
        return {'status': 'indisponible', 'message': 'Packs MakeHuman non installés.'}
    return {'status': 'ok', **rayons,
            'message': 'Noms à passer à create_human_figure (skin, hair, clothes).'}


def _corps_modulable(scene, name, gender, height_m, position, age_years, muscle, weight, rig, tenue=None):
    """Corps MPFB (MakeHuman) : homme ou femme, âge, musculature et corpulence réglables.

    Installé le 2026-12-13 à la demande de l'utilisateur, pour ce que Z-Anatomy ne
    donne pas : un corps de femme, une morphologie, un squelette à poser. Le
    maillage de base est neutre (ni organes ni cheveux) ; teinte argile ici, les
    peaux et vêtements demandent les packs d'assets MakeHuman, non installés.
    """
    humain, cibles = _services_mpfb()
    macro = cibles.get_default_macro_info_dict()
    macro.update(gender=1.0 if gender == 'homme' else 0.0, age=_age_mpfb(age_years),
                 muscle=muscle, weight=weight)
    echelle = 0.1
    for passe in (0, 1):
        corps = humain.create_human(macro_detail_dict=macro, scale=echelle)
        bpy.context.view_layer.update()
        mesuree = _hauteur_visible(corps)
        if passe or abs(mesuree - height_m) < 0.002:
            break
        # La taille dépend de la morphologie : on la mesure, puis on refait à l'échelle.
        echelle *= height_m / mesuree
        maillage = corps.data
        bpy.data.objects.remove(corps, do_unlink=True)
        bpy.data.meshes.remove(maillage)
    if tenue is None:
        corps.data.materials.clear()
        corps.data.materials.append(_materiau('Argile', (0.62, 0.62, 0.62)))
    for face in corps.data.polygons:
        face.use_smooth = True
    lissage = corps.modifiers.new('Lissage', 'SUBSURF')
    lissage.levels, lissage.render_levels = 1, 2
    racine = corps
    if rig:
        squelette = humain.add_builtin_rig(corps, 'default')
        if squelette is None:
            raise LookupError('squelette MPFB « default » introuvable')
        corps.name = f'{name}_corps'
        racine = squelette
        racine.data.name = name
    racine.name = name
    if tenue is not None:
        # Après le squelette : chaque pièce s'y rattache et suit la pose.
        humain.set_character_skin(tenue['peau'][1], corps, skin_type='MAKESKIN')
        avant = set(bpy.data.objects)
        chaussures = []
        for genre_piece, (nom, fichier) in tenue['pieces']:
            humain.add_mhclo_asset(fichier, corps, asset_type=genre_piece)
            if genre_piece == 'Clothes' and nom.startswith('shoes'):
                chaussures += [o for o in set(bpy.data.objects) - avant if o.type == 'MESH']
            avant = set(bpy.data.objects)
        vetements = [o for o in _descendants(racine) if o.type == 'MESH' and o is not corps
                     and o not in chaussures and any(o.name.endswith(f'.{v}') for v in tenue['vetements'])]
        _rentrer_sous_le_pantalon(chaussures, vetements, height_m)
        racine['klody_tenue'] = json.dumps({
            'peau': tenue['peau'][0], 'cheveux': tenue['cheveux'],
            'vetements': tenue['vetements']}, ensure_ascii=False)
    corps.data.name = corps.name
    racine.location = position
    racine[_CLE] = True
    racine['klody_genre'] = gender
    racine['klody_hauteur_m'] = height_m
    for cle, valeur in (('age_years', age_years), ('muscle', muscle), ('weight', weight)):
        racine[f'klody_{cle}'] = valeur
    for obj in bpy.context.view_layer.objects:
        obj.select_set(False)
    return racine


def _rentrer_sous_le_pantalon(chaussures, vetements, height_m):
    """Masque la tige des chaussures (chaussette comprise) cachée sous un bas long.

    Vu à l'image le 2026-12-16 : deux taches blanches aux chevilles du jean. Passées en
    couleurs franches, c'était la chaussette de `shoes04` qui traversait le tissu, pas
    la peau. Tout ce qui, de la chaussure, monte plus haut que l'ourlet le plus bas des
    vêtements est sous le tissu : on le masque. Jupe ou short : l'ourlet est au-dessus
    de la chaussure, rien n'est masqué, la chaussette reste visible.
    """
    if not chaussures or not vetements:
        return 0
    bpy.context.view_layer.update()
    ourlet = min((v.matrix_world @ s.co).z for v in vetements for s in v.data.vertices)
    seuil = ourlet + _MARGE_OURLET * height_m / _HAUTEUR_REF
    masques = 0
    for chaussure in chaussures:
        caches = [s.index for s in chaussure.data.vertices if (chaussure.matrix_world @ s.co).z > seuil]
        if not caches:
            continue
        groupe = chaussure.vertex_groups.new(name='Klody_sous_le_pantalon')
        groupe.add(caches, 1.0, 'REPLACE')
        masque = chaussure.modifiers.new('Klody_sous_le_pantalon', 'MASK')
        masque.vertex_group, masque.invert_vertex_group = groupe.name, True
        masques += len(caches)
    return masques


# Au-dessus de l'ourlet : la chaussure doit rester visible jusqu'au bord du tissu, pas plus.
_MARGE_OURLET = 0.015
_Z_ANATOMY_DEFAUT = '~/Library/Application Support/Blender/Asset Libraries/Z-Anatomy/assets/Z-Anatomy.blend'
_BANQUES = ('objects', 'meshes', 'curves', 'fonts', 'materials', 'collections', 'images',
            'textures', 'node_groups')


def _fichier_z_anatomy(library_blend):
    candidats = [Path(library_blend).expanduser()] if library_blend else []
    for lib in bpy.context.preferences.filepaths.asset_libraries:
        if lib.name.casefold() == 'z-anatomy':
            racine = Path(bpy.path.abspath(lib.path)).expanduser()
            if racine.is_dir():
                candidats += sorted(racine.rglob('*.blend'))[:20]
    candidats.append(Path(_Z_ANATOMY_DEFAUT).expanduser())
    for chemin in candidats:
        if chemin.is_file():
            return chemin
    raise LookupError('bibliothèque d\'assets Z-Anatomy absente')


def _corps_sculpte(scene, name, height_m, position, full_anatomy, library_blend=''):
    """Un corps d'homme d'une seule pièce, lissé, teinte argile.

    Demandé le 2026-12-13, image de référence à l'appui : un mannequin sculpté, pas
    un assemblage de formes. Z-Anatomy porte la surface du corps en ~240 plaques
    (« Pectoral region.l », « Palm.r »…) : elles sont soudées en un maillage, les
    ouvertures (orbites, narines) comblées. Sans `full_anatomy`, la plaque
    urogénitale est écartée et comblée de même : mannequin neutre.
    """
    chemin = _fichier_z_anatomy(library_blend)
    voulus = {n for n in _PLAQUES if full_anatomy or not n.startswith('Urogenital region')}
    avant = {banque: set(getattr(bpy.data, banque)) for banque in _BANQUES}
    maillage = None
    try:
        with bpy.data.libraries.load(str(chemin), link=False) as (src, dst):
            dst.objects = [n for n in src.objects if n in voulus]
        plaques = [o for o in dst.objects if o is not None and o.type == 'MESH']
        if len(plaques) < 0.9 * len(voulus):
            raise LookupError(f'{chemin.name} ne porte que {len(plaques)} des {len(voulus)} '
                              'plaques de surface attendues')
        # La position monde n'existe qu'une fois les objets évalués dans une scène.
        for obj in plaques:
            scene.collection.objects.link(obj)
        bpy.context.view_layer.update()
        bm = bmesh.new()
        for obj in plaques:
            morceau = bmesh.new()
            morceau.from_mesh(obj.data)
            morceau.transform(obj.matrix_world)
            tampon = bpy.data.meshes.new('klody_tampon')
            morceau.to_mesh(tampon)
            morceau.free()
            bm.from_mesh(tampon)
            bpy.data.meshes.remove(tampon)
        bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=0.0004)
        comble = bmesh.ops.holes_fill(bm, edges=[e for e in bm.edges if e.is_boundary], sides=0)
        bmesh.ops.triangulate(bm, faces=[f for f in comble['faces'] if len(f.verts) > 4])
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
        bas = min(v.co.z for v in bm.verts)
        haut = max(v.co.z for v in bm.verts)
        milieu = Vector((sum(v.co.x for v in bm.verts) / len(bm.verts),
                         sum(v.co.y for v in bm.verts) / len(bm.verts), bas))
        echelle = height_m / (haut - bas)
        bmesh.ops.transform(bm, verts=bm.verts[:],
                            matrix=Matrix.Scale(echelle, 4) @ Matrix.Translation(-milieu))
        for face in bm.faces:
            face.smooth = True
        maillage = bpy.data.meshes.new(name)
        bm.to_mesh(maillage)
        bm.free()
    finally:
        # Tout ce que le chargement a amené (plaques, parents, matériaux…) repart.
        for banque in _BANQUES:
            for bloc in set(getattr(bpy.data, banque)) - avant[banque]:
                if maillage is not None and bloc == maillage:
                    continue
                getattr(bpy.data, banque).remove(bloc)
    maillage.materials.append(_materiau('Argile', (0.62, 0.62, 0.62)))
    corps = bpy.data.objects.new(name, maillage)
    scene.collection.objects.link(corps)
    corps.location = position
    lissage = corps.modifiers.new('Lissage', 'SUBSURF')
    lissage.levels, lissage.render_levels = 1, 2
    corps[_CLE] = True
    corps['klody_style'] = 'sculpte'
    corps['klody_genre'] = 'homme'
    corps['klody_hauteur_m'] = height_m
    return corps


def _construire(scene, name, gender, height_m, position):
    g = _GABARITS[gender]
    k = height_m / _HAUTEUR_REF
    m = {nom: _materiau(nom, teinte) for nom, teinte in _TEINTES.items()}
    collection = scene.collection

    def p(x, y, z):
        return position + Vector((x, y, z)) * k

    racine = bpy.data.objects.new(name, None)
    racine.empty_display_type = 'PLAIN_AXES'
    racine.empty_display_size = 0.25 * k
    racine.location = position
    racine[_CLE] = True
    racine['klody_genre'] = gender
    racine['klody_hauteur_m'] = height_m
    _ORIGINES.clear()
    _ORIGINES[racine.name] = position
    collection.objects.link(racine)

    # Le personnage regarde vers -Y (la vue de face de Blender).
    bassin = _Piece('Bassin', p(0, 0, 0.96))
    bassin.boule(p(0, 0, 0.97), (g['bassin'] * k, 0.112 * k, 0.105 * k), m['Pantalon'])
    o_bassin = bassin.objet(collection, racine)

    torse = _Piece('Torse', p(0, 0, 1.02))
    torse.troncon(p(0, 0, 1.00), p(0, 0, 1.40), g['taille'] * k, g['buste'] * k, m['Haut'], aplati=0.62)
    torse.boule(p(0, 0, 1.40), (g['buste'] * k, 0.115 * k, 0.075 * k), m['Haut'])
    torse.boule(p(0, 0, 1.00), (g['taille'] * k, 0.09 * k, 0.06 * k), m['Haut'])
    # Trapèzes : la pente du cou vers les épaules.
    torse.boule(p(0, 0.005, 1.425), (0.125 * k, 0.085 * k, 0.055 * k), m['Haut'])
    for cote in (-1, 1):
        torse.boule(p(cote * g['epaule'], 0, 1.405), 0.056 * k, m['Haut'])
    if gender == 'femme':
        for cote in (-1, 1):
            torse.boule(p(cote * 0.075, -0.085, 1.29), (0.062 * k, 0.05 * k, 0.058 * k), m['Haut'])
    o_torse = torse.objet(collection, o_bassin)

    cou = _Piece('Cou', p(0, 0, 1.44))
    cou.troncon(p(0, 0, 1.42), p(0, -0.005, 1.56), 0.052 * k, 0.046 * k, m['Peau'])
    o_cou = cou.objet(collection, o_torse)

    tete = _Piece('Tete', p(0, 0, 1.55))
    centre = (0, -0.005, 1.665)
    tete.boule(p(*centre), (0.092 * k, 0.108 * k, 0.127 * k), m['Peau'])
    long = gender == 'femme'

    def chevelure(co):
        # Calotte + arrière du crâne ; le visage (y < 0, bas) reste dégagé.
        if co.z > 0.42:
            return True
        return co.y > 0.15 and co.z > (-1.1 if long else -0.45)

    tete.boule(p(0, 0.004, 1.672), (0.098 * k, 0.114 * k, (0.20 if long else 0.128) * k),
               m['Cheveux'], garder=chevelure)
    for cote in (-1, 1):
        tete.boule(p(cote * 0.034, -0.097, 1.685), (0.015 * k, 0.010 * k, 0.011 * k), m['Oeil'])
        tete.boule(p(cote * 0.034, -0.105, 1.685), 0.0062 * k, m['Sombre'])
        tete.troncon(p(cote * 0.018, -0.102, 1.707), p(cote * 0.052, -0.097, 1.709),
                     0.0045 * k, 0.0035 * k, m['Cheveux'])
        tete.boule(p(cote * 0.093, 0.0, 1.66), (0.011 * k, 0.019 * k, 0.029 * k), m['Peau'])
    tete.boule(p(0, -0.112, 1.648), (0.013 * k, 0.019 * k, 0.024 * k), m['Peau'])
    tete.boule(p(0, -0.101, 1.602), (0.027 * k, 0.008 * k, 0.0065 * k), m['Levres'])
    tete.objet(collection, o_cou)

    for cote, suffixe in ((-1, 'droit'), (1, 'gauche')):
        # À l'écran, le côté gauche du personnage est à droite : x > 0 = son bras gauche.
        epaule, coude = p(cote * g['epaule'], 0, 1.405), p(cote * (g['epaule'] + 0.055), 0.01, 1.13)
        poignet = p(cote * (g['epaule'] + 0.085), -0.03, 0.885)
        bras = _Piece(f'Bras_{suffixe}', epaule)
        bras.troncon(epaule, coude, 0.054 * k, 0.041 * k, m['Haut'])
        bras.boule(coude, 0.041 * k, m['Peau'])
        o_bras = bras.objet(collection, o_torse)
        avant = _Piece(f'Avant_bras_{suffixe}', coude)
        avant.troncon(coude, poignet, 0.040 * k, 0.029 * k, m['Peau'])
        o_avant = avant.objet(collection, o_bras)
        main = _Piece(f'Main_{suffixe}', poignet)
        paume = poignet + Vector((cote * 0.008, -0.008, -0.075)) * k
        main.boule(poignet, 0.029 * k, m['Peau'])
        main.boule(paume, (0.021 * k, 0.040 * k, 0.082 * k), m['Peau'])
        main.troncon(poignet + Vector((cote * -0.004, -0.03, -0.03)) * k,
                     poignet + Vector((cote * -0.012, -0.055, -0.085)) * k, 0.012 * k, 0.009 * k, m['Peau'])
        main.objet(collection, o_avant)

        hanche, genou = p(cote * g['hanche'], 0, 0.92), p(cote * 0.098, -0.005, 0.505)
        cheville = p(cote * 0.098, 0.01, 0.085)
        cuisse = _Piece(f'Cuisse_{suffixe}', hanche)
        cuisse.troncon(hanche, genou, 0.090 * k, 0.058 * k, m['Pantalon'])
        cuisse.boule(hanche, (0.090 * k, 0.100 * k, 0.090 * k), m['Pantalon'])
        o_cuisse = cuisse.objet(collection, o_bassin)
        jambe = _Piece(f'Jambe_{suffixe}', genou)
        jambe.boule(genou, 0.058 * k, m['Pantalon'])
        jambe.troncon(genou, cheville, 0.057 * k, 0.040 * k, m['Pantalon'])
        o_jambe = jambe.objet(collection, o_cuisse)
        pied = _Piece(f'Pied_{suffixe}', cheville)
        pied.boule(cheville, 0.044 * k, m['Chaussures'])
        pied.boule(cheville + Vector((cote * 0.008, -0.075, -0.040)) * k,
                   (0.050 * k, 0.130 * k, 0.045 * k), m['Chaussures'],
                   garder=lambda co: co.z > -0.92)
        pied.objet(collection, o_jambe)
    return racine


_DIRECTION_VUE = Vector((0.42, -1.0, 0.16)).normalized()


def _montrer_dans_la_vue(racine):
    """Sélectionne le personnage et le cadre dans chaque vue 3D ; rend le nombre de vues cadrées.

    Vécu le 2026-12-13 : `select_set` sur des objets tout juste liés lève tant que
    la couche de vue n'est pas à jour, et un `except` muet avalait tout — dans la
    fenêtre, le personnage restait minuscule en haut de l'écran. La vue est donc
    réglée par ses propres attributs, sans opérateur, et le résultat est compté.
    """
    bpy.context.view_layer.update()
    objets = list(_descendants(racine))
    for obj in bpy.context.view_layer.objects:
        obj.select_set(obj in objets)
    bpy.context.view_layer.objects.active = racine
    mini, maxi = _boite([o for o in objets if o.type == 'MESH'])
    cadrees = 0
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type != 'VIEW_3D':
                continue
            vue = area.spaces.active.region_3d
            vue.view_perspective = 'PERSP'
            vue.view_location = (mini + maxi) / 2
            vue.view_rotation = (-_DIRECTION_VUE).to_track_quat('-Z', 'Y')
            # Marge large : la vue est souvent bien plus large que haute.
            vue.view_distance = (maxi - mini).length * 1.45
            area.tag_redraw()
            if racine.get('klody_tenue') and area.spaces.active.shading.type == 'SOLID':
                # Vécu : en ombrage « solide », peau et vêtements s'affichent en gris.
                area.spaces.active.shading.type = 'MATERIAL'
            cadrees += 1
    return cadrees


def _cibles(scene, object_names):
    if object_names:
        absents = [n for n in object_names if n not in scene.objects]
        if absents:
            raise ValueError(f'Objets absents de la scène : {absents}')
        objets = {o for n in object_names for o in _descendants(scene.objects[n])}
    else:
        objets = set(scene.objects)
    return [o for o in objets if o.type in {'MESH', 'CURVE', 'SURFACE', 'META', 'FONT'}
            and not o.hide_render and o.visible_get()]


def _boite(objets):
    # Objets ÉVALUÉS : la boîte suit les modificateurs (aides MPFB masquées comprises).
    # Mise à jour d'abord : un objet tout juste créé ou rattaché à un squelette rend
    # sinon sa boîte par défaut, et la vue 3D se centrait sur les pieds.
    bpy.context.view_layer.update()
    graphe = bpy.context.evaluated_depsgraph_get()
    coins = [o.matrix_world @ Vector(c) for o in objets for c in o.evaluated_get(graphe).bound_box]
    mini = Vector(min(c[i] for c in coins) for i in range(3))
    maxi = Vector(max(c[i] for c in coins) for i in range(3))
    return mini, maxi


def render_preview(output_path='', object_names=None, use_scene_camera=False, size_px=900):
    """Render a framed preview and measure how much of the image the objects cover."""
    import numpy

    scene = bpy.context.scene
    if not 200 <= size_px <= 2000:
        raise ValueError('size_px doit être entre 200 et 2000')
    bpy.context.view_layer.update()
    objets = _cibles(scene, object_names or [])
    if not objets:
        return {'status': 'vide', 'message': 'Aucun objet visible à rendre dans la scène.'}
    if use_scene_camera and scene.camera is None:
        raise ValueError('use_scene_camera demandé, mais la scène n\'a pas de caméra.')
    chemin = Path(output_path).expanduser() if output_path else (
        Path(tempfile.gettempdir()) / 'klody_blender' / f'apercu_{objets[0].name}.png')
    if object_names and not output_path:
        chemin = chemin.with_name(f'apercu_{object_names[0]}.png')
    if use_scene_camera and not output_path:
        # Autre fichier : vécu, un rendu raté par la caméra de la scène écrasait l'aperçu vérifié.
        chemin = chemin.with_name(f'{chemin.stem}_camera_scene.png')
    if chemin.suffix.lower() != '.png':
        chemin = chemin.with_suffix('.png')
    chemin.parent.mkdir(parents=True, exist_ok=True)

    mini, maxi = _boite(objets)
    centre, etendue = (mini + maxi) / 2, maxi - mini
    rayon = max(etendue.length / 2, 1e-3)
    cote_large = max(etendue.x, etendue.y)
    if etendue.z > 1.6 * cote_large:
        largeur, hauteur = int(size_px * 0.6), size_px
    elif etendue.z > 1.1 * cote_large:
        largeur, hauteur = int(size_px * 0.8), size_px
    else:
        largeur, hauteur = size_px, int(size_px * 0.75)

    rendu = scene.render
    reglages = scene.render.image_settings
    avant = {
        'camera': scene.camera, 'engine': rendu.engine, 'x': rendu.resolution_x,
        'y': rendu.resolution_y, 'pct': rendu.resolution_percentage, 'chemin': rendu.filepath,
        'transparent': rendu.film_transparent, 'format': reglages.file_format,
        'mode': reglages.color_mode,
    }
    temporaires, lumieres_tues = [], []
    # Objets nommés ⇒ eux seuls sont rendus : le taux mesuré est le leur, pas
    # celui d'un décor qui remplirait l'image à leur place.
    ecartes = [o for o in scene.objects if object_names and o not in objets
               and o.type not in {'LIGHT', 'CAMERA'} and not o.hide_render]
    try:
        for obj in ecartes:
            obj.hide_render = True
        if not use_scene_camera:
            donnees = bpy.data.cameras.new('Klody_Apercu')
            donnees.lens, donnees.sensor_width = 60.0, 36.0
            camera = bpy.data.objects.new('Klody_Apercu', donnees)
            scene.collection.objects.link(camera)
            temporaires.append((camera, donnees, bpy.data.cameras))
            # L'angle du PETIT côté de l'image décide de la distance.
            angle = 2 * math.atan(36.0 * min(largeur, hauteur) / max(largeur, hauteur) / 2 / 60.0)
            direction = _DIRECTION_VUE
            orientation = (-direction).to_track_quat('-Z', 'Y')
            droite, haut = orientation @ Vector((1, 0, 0)), orientation @ Vector((0, 1, 0))
            demi_petit = math.tan(angle / 2)
            demi_x = demi_petit * (largeur / min(largeur, hauteur))
            demi_y = demi_petit * (hauteur / min(largeur, hauteur))
            # Plus petite distance où les huit coins de la boîte tiennent dans le cadre.
            distance = 0.0
            for i in range(8):
                coin = Vector((maxi if i & 1 else mini)[0:1] + (maxi if i & 2 else mini)[1:2]
                              + (maxi if i & 4 else mini)[2:3]) - centre
                avance = coin.dot(direction)
                distance = max(distance, abs(coin.dot(droite)) / demi_x + avance,
                               abs(coin.dot(haut)) / demi_y + avance)
            distance *= 1.10
            camera.location = centre + direction * distance
            camera.rotation_euler = orientation.to_euler()
            donnees.clip_start, donnees.clip_end = max(distance - rayon * 3, 0.01), distance + rayon * 6
            scene.camera = camera
            # Éclairage de studio le temps du rendu ; celui de la scène est rétabli ensuite.
            for obj in scene.objects:
                if obj.type == 'LIGHT' and not obj.hide_render:
                    obj.hide_render = True
                    lumieres_tues.append(obj)
            for nom, vers, energie in (('Cle', (0.9, -1.0, 1.3), 3.2), ('Appoint', (-1.0, -0.6, 0.5), 1.3),
                                       ('Contre', (0.2, 1.0, 0.9), 1.8)):
                soleil = bpy.data.lights.new(f'Klody_{nom}', 'SUN')
                soleil.energy, soleil.angle = energie, math.radians(12)
                lampe = bpy.data.objects.new(f'Klody_{nom}', soleil)
                scene.collection.objects.link(lampe)
                lampe.rotation_euler = Vector(vers).normalized().to_track_quat('Z', 'Y').to_euler()
                temporaires.append((lampe, soleil, bpy.data.lights))
        for moteur in ('BLENDER_EEVEE', 'BLENDER_EEVEE_NEXT'):
            try:
                rendu.engine = moteur
                break
            except TypeError:
                continue
        rendu.resolution_x, rendu.resolution_y, rendu.resolution_percentage = largeur, hauteur, 100
        rendu.film_transparent = True
        reglages.file_format, reglages.color_mode = 'PNG', 'RGBA'
        rendu.filepath = str(chemin)
        bpy.ops.render.render(write_still=True)
    finally:
        scene.camera = avant['camera']
        rendu.engine = avant['engine']
        rendu.resolution_x, rendu.resolution_y = avant['x'], avant['y']
        rendu.resolution_percentage, rendu.filepath = avant['pct'], avant['chemin']
        rendu.film_transparent = avant['transparent']
        reglages.file_format = avant['format']
        reglages.color_mode = avant['mode']
        for obj in lumieres_tues + ecartes:
            obj.hide_render = False
        for obj, donnees, banque in temporaires:
            bpy.data.objects.remove(obj, do_unlink=True)
            banque.remove(donnees)

    image = bpy.data.images.load(str(chemin), check_existing=False)
    try:
        w, h = image.size
        pixels = numpy.empty(w * h * 4, dtype=numpy.float32)
        image.pixels.foreach_get(pixels)
        pixels = pixels.reshape(h, w, 4)
        alpha = pixels[:, :, 3:4]
        couverture = float((alpha > 0.5).mean())
        # Fond de studio : dégradé clair, posé sous le rendu transparent.
        degrade = numpy.linspace(0.62, 0.90, h, dtype=numpy.float32).reshape(h, 1, 1)
        fond = numpy.concatenate([degrade * 0.96, degrade * 0.97, degrade], axis=2)
        pixels[:, :, :3] = pixels[:, :, :3] * alpha + fond * (1 - alpha)
        pixels[:, :, 3] = 1.0
        image.pixels.foreach_set(pixels.ravel())
        image.filepath_raw = str(chemin)
        image.file_format = 'PNG'
        image.save()
    finally:
        bpy.data.images.remove(image)

    resultat = {
        'fichier': str(chemin), 'largeur': w, 'hauteur': h,
        'couverture_pct': round(couverture * 100, 1), 'objets_cadres': len(objets),
        'camera': 'scène' if use_scene_camera else 'cadrage automatique',
    }
    if couverture < _COUVERTURE_MIN:
        resultat['status'] = 'vide'
        resultat['message'] = (
            f"IMAGE VIDE : les objets couvrent {resultat['couverture_pct']} % de l'image. "
            + ("La caméra de la scène ne les regarde pas : rappeler render_preview sans "
               "use_scene_camera pour un cadrage automatique." if use_scene_camera
               else "Les objets sont masqués au rendu ou sans surface.")
            + " Rien n'est à montrer à l'utilisateur tant que ce taux reste nul.")
    else:
        resultat['status'] = 'ok'
        if not use_scene_camera:
            # Vécu : le modèle lisait « 18 % » comme « trop petit », déplaçait la caméra, puis
            # agrandissait le personnage ×2. Le taux mesure une SURFACE : le dire.
            resultat['cadrage'] = _CADRAGE_OK
    return resultat


# Plaques de surface du corps dans Z-Anatomy (collection « Regions of human body »),
# relevées le 2026-12-13 : maillages .l/.r seulement, les .j/.g sont des étiquettes.
_PLAQUES = (
    'Anal region.l', 'Anal region.r', 'Angle of mouth.l', 'Angle of mouth.r',
    'Anterior notch of auricle.l', 'Anterior notch of auricle.r', 'Anterior region of ankle.l',
    'Anterior region of ankle.r', 'Anterior region of arm.l', 'Anterior region of arm.r',
    'Anterior region of elbow.l', 'Anterior region of elbow.r', 'Anterior region of forearm.l',
    'Anterior region of forearm.r', 'Anterior region of knee.l', 'Anterior region of knee.r',
    'Anterior region of leg.l', 'Anterior region of leg.r', 'Anterior region of thigh.l',
    'Anterior region of thigh.r', 'Anterior region of wrist.l', 'Anterior region of wrist.r',
    'Antihelix.l', 'Antihelix.r', 'Antitragus.l', 'Antitragus.r', 'Apex of auricle.l',
    'Apex of auricle.r', 'Auricular region.l', 'Auricular region.r', 'Auricular tubercle.l',
    'Auricular tubercle.r', 'Buccal region.l', 'Buccal region.r', 'Carotid triangle.l',
    'Carotid triangle.r', 'Cavity of concha.l', 'Cavity of concha.r', 'Concha of auricle.l',
    'Concha of auricle.r', 'Crura of antihelix.l', 'Crura of antihelix.r', 'Cubital fossa.l',
    'Cubital fossa.r', 'Cymba conchae.l', 'Cymba conchae.r', 'Deltoid region.l', 'Deltoid region.r',
    'Deltopectoral triangle.l', 'Deltopectoral triangle.r', 'Distal transverse arch of foot.l',
    'Distal transverse arch of foot.r', 'Dorsal surfaces of digits of foot.l',
    'Dorsal surfaces of digits of foot.r', 'Dorsal surfaces of digits of hand.l',
    'Dorsal surfaces of digits of hand.r', 'Dorsum of foot.l', 'Dorsum of foot.r',
    'Dorsum of hand.l', 'Dorsum of hand.r', 'Eminentia conchae.l', 'Eminentia conchae.r',
    'Eminentia fossae triangularis.l', 'Eminentia fossae triangularis.r', 'Eminentia scaphae.l',
    'Eminentia scaphae.r', 'Epigastric region.l', 'Epigastric region.r', 'Eyebrow.l', 'Eyebrow.r',
    'Femoral triangle.l', 'Femoral triangle.r', 'Fossa antihelica.l', 'Fossa antihelica.r',
    'Frontal region.l', 'Frontal region.r', 'Gluteal fold.l', 'Gluteal fold.r', 'Gluteal region.l',
    'Gluteal region.r', 'Greater supraclavicular fossa.l', 'Greater supraclavicular fossa.r',
    'Hallucial eminence.l', 'Hallucial eminence.r', 'Heel region.l', 'Heel region.r', 'Helix.l',
    'Helix.r', 'Hip region.l', 'Hip region.r', 'Hypochondriac region.l', 'Hypochondriac region.r',
    'Hypogastric region.l', 'Hypogastric region.r', 'Infra-orbital region.l',
    'Infra-orbital region.r', 'Infraclavicular fossa.l', 'Infraclavicular fossa.r',
    'Inframammary region.l', 'Inframammary region.r', 'Infrascapular region.l',
    'Infrascapular region.r', 'Inguinal region.l', 'Inguinal region.r', 'Interscapular region.l',
    'Interscapular region.r', 'Intertragic incisure.l', 'Intertragic incisure.r',
    'Labial commissure.l', 'Labial commissure.r', 'Lateral bicipital groove.l',
    'Lateral bicipital groove.r', 'Lateral border of foot.l', 'Lateral border of foot.r',
    'Lateral border of forearm.l', 'Lateral border of forearm.r', 'Lateral malleolus.l',
    'Lateral malleolus.r', 'Lateral part of longitudinal arch of foot.l',
    'Lateral part of longitudinal arch of foot.r', 'Lateral region of abdomen.l',
    'Lateral region of abdomen.r', 'Lateral region of neck.l', 'Lateral region of neck.r',
    'Lateral region of thorax.l', 'Lateral region of thorax.r', 'Lateral retromalleolar region.l',
    'Lateral retromalleolar region.r', 'Lesser supraclavicular fossa.l',
    'Lesser supraclavicular fossa.r', 'Lobule of auricle.l', 'Lobule of auricle.r',
    'Lumbar region.l', 'Lumbar region.r', 'Mammary region.l', 'Mammary region.r',
    'Mastoid region.l', 'Mastoid region.r', 'Medial bicipital groove.l',
    'Medial bicipital groove.r', 'Medial border of foot.l', 'Medial border of foot.r',
    'Medial border of forearm.l', 'Medial border of forearm.r', 'Medial malleolus.l',
    'Medial malleolus.r', 'Medial part of longitudinal arch of foot.l',
    'Medial part of longitudinal arch of foot.r', 'Medial retromalleolar region.l',
    'Medial retromalleolar region.r', 'Mental region.l', 'Mental region.r', 'Mentolabial sulcus.l',
    'Mentolabial sulcus.r', 'Metatarsal region.l', 'Metatarsal region.r', 'Muscular triangle.l',
    'Muscular triangle.r', 'Nasal region.l', 'Nasal region.r', 'Nasolabial sulcus.l',
    'Nasolabial sulcus.r', 'Occipital region.l', 'Occipital region.r', 'Oral region.l',
    'Oral region.r', 'Orbital region.l', 'Orbital region.r', 'Palm.l', 'Palm.r',
    'Palmar surfaces of digits of hand.l', 'Palmar surfaces of digits of hand.r',
    'Parietal region.l', 'Parietal region.r', 'Parotideomasseteric region.l',
    'Parotideomasseteric region.r', 'Pectoral region.l', 'Pectoral region.r', 'Philtrum.l',
    'Philtrum.r', 'Plantar surfaces of digits of foot.l', 'Plantar surfaces of digits of foot.r',
    'Popliteal fossa.l', 'Popliteal fossa.r', 'Posterior auricular groove.l',
    'Posterior auricular groove.r', 'Posterior region of arm.l', 'Posterior region of arm.r',
    'Posterior region of elbow.l', 'Posterior region of elbow.r', 'Posterior region of forearm.l',
    'Posterior region of forearm.r', 'Posterior region of knee.l', 'Posterior region of knee.r',
    'Posterior region of leg.l', 'Posterior region of leg.r', 'Posterior region of neck.l',
    'Posterior region of neck.r', 'Posterior region of thigh.l', 'Posterior region of thigh.r',
    'Posterior region of wrist.l', 'Posterior region of wrist.r', 'Presternal region.l',
    'Presternal region.r', 'Proximal transverse arch of foot.l',
    'Proximal transverse arch of foot.r', 'Radial foveola.l', 'Radial foveola.r', 'Sacral region.l',
    'Sacral region.r', 'Scapha.l', 'Scapha.r', 'Scapular region.l', 'Scapular region.r', 'Sole.l',
    'Sole.r', 'Sternocleidomastoid region.l', 'Sternocleidomastoid region.r',
    'Submandibular triangle.l', 'Submandibular triangle.r', 'Submental triangle.l',
    'Submental triangle.r', 'Temporal region.l', 'Temporal region.r', 'Tragus.l', 'Tragus.r',
    'Triangular fossa.l', 'Triangular fossa.r', 'Tubercle of upper lip.l',
    'Tubercle of upper lip.r', 'Umbilical region.l', 'Umbilical region.r', 'Umbilicus.l',
    'Umbilicus.r', 'Urogenital region.l', 'Urogenital region.r', 'Vertebral region.l',
    'Vertebral region.r', 'Zygomatic region.l', 'Zygomatic region.r',
)
