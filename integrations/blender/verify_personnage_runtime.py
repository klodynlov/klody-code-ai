"""Contrôles en vrai bpy ; lancer avec Blender --background --factory-startup --python."""
import importlib.util
import json
import tempfile
from pathlib import Path

import bpy
from mathutils import Vector

spec = importlib.util.spec_from_file_location('runtime', Path(__file__).with_name('personnage_runtime.py'))
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
checks = {}
scene = bpy.context.scene
with tempfile.TemporaryDirectory(prefix='klody-personnage-') as tmp:
    avant = (scene.render.engine, scene.camera.name, scene.render.resolution_x,
             scene.render.film_transparent, scene.render.filepath)
    r = mod.create_human_figure(style='articule', output_path=f'{tmp}/homme.png')
    checks['statut_ok'] = r['status'] == 'ok' and r['apercu']['status'] == 'ok'
    checks['seize_pieces'] = len(r['pieces']) == 16 and {'Tete', 'Torse', 'Bras_gauche', 'Jambe_droit',
                                                         'Main_gauche', 'Pied_droit'} <= set(r['pieces'])
    checks['cube_retire'] = r['cube_par_defaut_retire'] and 'Cube' not in scene.objects
    checks['image_ecrite'] = Path(r['apercu']['fichier']).stat().st_size > 10_000
    checks['personnage_vu'] = 8.0 < r['apercu']['couverture_pct'] < 60.0
    coins = [o.matrix_world @ Vector(c) for o in mod._descendants(scene.objects['Homme'])
             if o.type == 'MESH' for c in o.bound_box]
    checks['hauteur_1m80'] = abs(max(c.z for c in coins) - 1.80) < 0.03 and abs(min(c.z for c in coins)) < 0.03
    tete, pied = scene.objects['Tete'], scene.objects['Pied_gauche']
    checks['tete_en_haut_pieds_au_sol'] = tete.matrix_world.translation.z > 1.5 and pied.matrix_world.translation.z < 0.2
    checks['scene_retablie'] = avant == (scene.render.engine, scene.camera.name, scene.render.resolution_x,
                                          scene.render.film_transparent, scene.render.filepath)
    checks['aucun_temporaire'] = not [o.name for o in bpy.data.objects if o.name.startswith('Klody_')] \
        and not [d.name for d in list(bpy.data.cameras) + list(bpy.data.lights) if d.name.startswith('Klody_')]
    checks['lumiere_scene_rallumee'] = not scene.objects['Light'].hide_render
    checks['personnage_selectionne'] = len(bpy.context.selected_objects) == 17 and 'vues_3d_cadrees' in r

    n = len(scene.objects)
    r2 = mod.create_human_figure(style='articule', output_path=f'{tmp}/homme.png')
    checks['rejeu_sans_doublon'] = r2['deja_present'] and len(scene.objects) == n

    # L'incident : une caméra qui regarde ailleurs. L'image vide doit être DITE vide.
    scene.camera.rotation_euler = (0.0, 0.0, 0.0)
    scene.camera.location = (3.0, -4.0, 2.0)
    vide = mod.render_preview(output_path=f'{tmp}/vide.png', use_scene_camera=True)
    checks['camera_ailleurs_dit_vide'] = vide['status'] == 'vide' and vide['couverture_pct'] == 0.0 \
        and 'IMAGE VIDE' in vide['message']
    auto = mod.render_preview(output_path=f'{tmp}/auto.png')
    checks['cadrage_auto_voit'] = auto['status'] == 'ok' and auto['couverture_pct'] > 8.0

    femme = mod.create_human_figure(name='Femme', gender='femme', height_m=1.65, location_x=1.0,
                                    output_path=f'{tmp}/femme.png')
    checks['femme_ok'] = femme['status'] == 'ok' and femme['apercu']['couverture_pct'] > 8.0
    # Demandée « sculptée » par défaut : servie autrement, et le résultat DIT pourquoi.
    checks['femme_sculptee_dit_son_repli'] = femme['style'] in {'modulable', 'articule'} \
        and 'Z-Anatomy' in femme['repli']

    # Corps modulable : l'extension MPFB est installée sur cette machine ou non.
    try:
        mod._services_mpfb()
        mpfb = True
    except LookupError:
        mpfb = False
        print('KLODY_PERSONNAGE_NOTE corps modulable NON vérifié : extension MPFB absente')
        sans = mod.create_human_figure(name='SansMpfb', style='modulable', location_x=5.0, preview=False)
        checks['sans_mpfb_repli_nomme'] = sans['style'] == 'articule' and 'MPFB' in sans['repli']
    if mpfb:
        checks['femme_par_mpfb'] = femme['style'] == 'modulable' and femme['pieces'] == ['Femme']
        checks['femme_hauteur'] = abs(mod._hauteur_visible(scene.objects['Femme']) - 1.65) < 0.01
        gras = mod.create_human_figure(name='Fort', style='modulable', weight=1.0, muscle=0.2, age_years=60,
                                       location_x=3.0, output_path=f'{tmp}/fort.png')
        mod.create_human_figure(name='Fin', style='modulable', weight=0.1, location_x=4.0, preview=False)

        def tour_de_taille(nom):
            # Largeur à la taille (bande 0,9-1,1 m), bras exclus ; l'envergure, elle, ne bouge pas.
            objet = scene.objects[nom]
            evalue = objet.evaluated_get(bpy.context.evaluated_depsgraph_get())
            xs = [v.co.x for v in evalue.data.vertices if 0.9 < v.co.z < 1.1 and abs(v.co.x) < 0.25]
            return max(xs) - min(xs)

        checks['corpulence_change_la_forme'] = gras['status'] == 'ok' \
            and tour_de_taille('Fort') > 1.15 * tour_de_taille('Fin')
        checks['morphologie_rapportee'] = gras['morphologie'] == {'age_years': 60.0, 'muscle': 0.2, 'weight': 1.0}
        pose = mod.create_human_figure(name='Pose', style='modulable', rig=True, location_x=6.0,
                                       output_path=f'{tmp}/pose.png')
        racine = scene.objects['Pose']
        checks['squelette_pose'] = racine.type == 'ARMATURE' and len(racine.data.bones) > 50 \
            and pose['pieces'] == ['Pose_corps'] and pose['apercu']['couverture_pct'] > 5.0
        rejeu = mod.create_human_figure(name='Pose', style='modulable', rig=True, preview=False)
        mini, maxi = mod._boite([scene.objects['Pose_corps']])
        checks['boite_du_corps_pose'] = abs((maxi - mini).z - 1.80) < 0.02 and mini.z > -0.02
        sans_nom = mod.create_human_figure(gender='femme', location_x=8.0, preview=False)
        checks['nom_par_defaut_suit_le_genre'] = sans_nom['personnage'].startswith('Femme') or sans_nom['deja_present']
        checks['modulable_rejeu_sans_doublon'] = rejeu['deja_present']
        mod.create_human_figure(name='Pose', style='articule', replace=True, location_x=6.0, preview=False)

        # Peau, cheveux, vêtements : packs MakeHuman installés sur cette machine ou non.
        liste = mod.list_human_assets()
        if liste['status'] != 'ok':
            print('KLODY_PERSONNAGE_NOTE tenues NON vérifiées : packs MakeHuman absents')
            nu = mod.create_human_figure(name='SansPack', dressed=True, location_x=10.0, preview=False)
            checks['sans_pack_repli_nomme'] = nu['style'] == 'articule' and 'packs' in nu['repli']
        else:
            checks['liste_des_assets'] = min(len(liste[r]) for r in ('skins', 'hair', 'clothes')) > 3
            vetu = mod.create_human_figure(name='Vetu', dressed=True, rig=True, height_m=1.75,
                                           location_x=10.0, output_path=f'{tmp}/vetu.png')
            # Demandé habillé sans style : le corps sculpté n'a pas de tenue, et le résultat le dit.
            checks['habille_passe_en_modulable'] = vetu['status'] == 'ok' and vetu['style'] == 'modulable' \
                and 'sculpte' in vetu['repli']
            checks['tenue_rapportee'] = vetu['tenue']['peau'] == 'young_caucasian_male' \
                and bool(vetu['tenue']['cheveux']) and len(vetu['tenue']['vetements']) == 2
            checks['tenue_dans_les_pieces'] = len(vetu['pieces']) == 7 and vetu['apercu']['couverture_pct'] > 5.0
            corps = scene.objects['Vetu_corps']
            checks['peau_a_la_place_de_l_argile'] = all('Argile' not in (m.name if m else '')
                                                       for m in corps.data.materials)
            hauts = [(o.matrix_world @ Vector(c)).z for o in mod._descendants(scene.objects['Vetu'])
                     if o.type == 'MESH' and o is not corps for c in o.bound_box]
            # Les pièces suivent la taille demandée (cheveux compris, donc un peu au-dessus).
            checks['tenue_a_l_echelle'] = 1.70 < max(hauts) < 1.90 and min(hauts) > -0.05
            choisi = mod.create_human_figure(name='Choisi', style='modulable', gender='femme', age_years=70,
                                             skin='old_african_female', hair='afro', clothes=['female_elegantsuit'],
                                             location_x=11.5, preview=False)
            checks['noms_partiels_resolus'] = choisi['tenue'] == {
                'peau': 'old_african_female', 'cheveux': 'afro01', 'vetements': ['female_elegantsuit01']}
            costume = mod.create_human_figure(name='Costume', outfit='costume', location_x=14.0,
                                              output_path=f'{tmp}/costume.png')
            checks['outfit_costume'] = costume['status'] == 'ok' \
                and costume['tenue']['vetements'] == ['male_elegantsuit01', 'shoes01']
            for tenue, par_genre in mod._TENUES.items():
                for vetements in par_genre.values():
                    checks[f'tenue_{tenue}_installee'] = checks.get(f'tenue_{tenue}_installee', True) \
                        and all(mod._choisir('clothes', nom)[0] == nom for nom in vetements)
            # Mineur : habillé quoi qu'on demande, à la taille de son âge, jamais sculpté ni détaillé.
            enfant = mod.create_human_figure(gender='enfant', location_x=40.0, output_path=f'{tmp}/enfant.png')
            checks['enfant_habille_d_office'] = enfant['status'] == 'ok' and enfant['style'] == 'modulable' \
                and enfant['personnage'] == 'Enfant' and len(enfant['tenue']['vetements']) == 2 \
                and enfant['morphologie']['age_years'] == 8.0 and 'mineur' in enfant
            # Toutes les pièces : les pieds du corps sont masqués sous les chaussures.
            cimes = [(o.matrix_world @ Vector(c)).z for o in mod._descendants(scene.objects['Enfant'])
                     if o.type == 'MESH' for c in o.bound_box]
            checks['enfant_a_sa_taille'] = enfant['hauteur_m'] == 1.28 \
                and 1.24 < max(cimes) < 1.36 and min(cimes) > -0.05
            force = mod.create_human_figure(name='Force', gender='fille', age_years=12, style='sculpte',
                                            full_anatomy=True, outfit='sport', clothes=['shoes01'],
                                            muscle=1.0, location_x=42.0, preview=False)
            checks['mineur_rien_ne_le_deshabille'] = force['style'] == 'modulable' \
                and force['tenue']['vetements'] == ['female_casualsuit01', 'shoes04'] \
                and force['morphologie']['muscle'] == 0.4 and 'anatomie' not in force \
                and all(mot in force['mineur'] for mot in ('full_anatomy refusé', 'clothes ignoré', "'sport' remplacé"))
            ado = mod.create_human_figure(name='Ado', age_years=17.9, full_anatomy=True, location_x=44.0, preview=False)
            checks['dix_sept_ans_est_mineur'] = ado['style'] == 'modulable' and 'mineur' in ado and bool(ado['tenue'])
            adulte = mod.create_human_figure(name='Adulte', age_years=18, location_x=46.0, preview=False)
            checks['dix_huit_ans_est_adulte'] = 'mineur' not in adulte and adulte['hauteur_m'] == 1.8
            # Chaussette sous le pantalon masquée (elle traversait le jean) ; sous une jupe, elle reste.
            def tige_masquee(personnage):
                return [len([s for s in o.data.vertices if s.groups]) > 50 and o.modifiers['Klody_sous_le_pantalon'].invert_vertex_group
                        for o in mod._descendants(scene.objects[personnage])
                        if o.type == 'MESH' and 'shoes' in o.name and 'Klody_sous_le_pantalon' in o.modifiers]
            jean = mod.create_human_figure(name='Jean', gender='femme', outfit='decontracte', location_x=50.0, preview=False)
            jupe = mod.create_human_figure(name='Jupe', gender='femme', outfit='costume', location_x=52.0, preview=False)
            checks['chaussette_masquee_sous_le_jean'] = tige_masquee('Jean') == [True]
            checks['chaussette_visible_sous_la_jupe'] = tige_masquee('Jupe') == [] and len(jupe['pieces']) == len(jean['pieces'])
            checks['tige_masquee_avec_squelette'] = tige_masquee('Vetu') == [True]
            try:
                mod.create_human_figure(name='Faux2', outfit='scaphandre', preview=False)
                checks['outfit_inconnu_refuse'] = False
            except ValueError:
                checks['outfit_inconnu_refuse'] = 'Faux2' not in bpy.data.objects
            change = mod.create_human_figure(name='Costume', outfit='decontracte', location_x=14.0, preview=False)
            checks['autre_tenue_reconstruit'] = change['reconstruit'] and not change['deja_present'] \
                and change['tenue']['vetements'] == ['male_casualsuit02', 'shoes02'] \
                and len([o for o in bpy.data.objects if o.name.startswith('Costume')]) == 7
            meme = mod.create_human_figure(name='Costume', outfit='decontracte', location_x=14.0, preview=False)
            checks['meme_demande_ne_reconstruit_pas'] = meme['deja_present'] and not meme['reconstruit']
            vrai = mod.render_preview(object_names=['Costume'])
            cam = bpy.data.objects.new('CamTest', bpy.data.cameras.new('CamTest'))
            scene.collection.objects.link(cam)
            ancienne, scene.camera = scene.camera, cam
            autre = mod.render_preview(object_names=['Costume'], use_scene_camera=True)
            scene.camera = ancienne
            checks['camera_de_scene_n_ecrase_pas_l_apercu'] = autre['fichier'] != vrai['fichier']
            checks['cadrage_dit_correct'] = 'CORRECT' in vrai['cadrage'] and 'cadrage' not in autre
            homme = mod._choisir('clothes', 'male_elegantsuit')[0]
            checks['male_n_est_pas_female'] = homme == 'male_elegantsuit01'
            avant = len(bpy.data.objects)
            try:
                mod.create_human_figure(name='Faux', skin='martien', location_x=13.0, preview=False)
                checks['nom_faux_refuse_sans_reste'] = False
            except ValueError as ex:
                checks['nom_faux_refuse_sans_reste'] = 'list_human_assets' in str(ex) \
                    and len(bpy.data.objects) == avant
            mod.create_human_figure(name='Vetu', style='articule', replace=True, location_x=10.0, preview=False)
            checks['remplacement_retire_la_tenue'] = not [o.name for o in bpy.data.objects
                                                          if o.name.startswith('Vetu_corps')]
        checks['remplacement_retire_squelette_et_corps'] = 'Pose_corps' not in bpy.data.objects \
            and scene.objects['Pose'].type == 'EMPTY'

    # Deux personnages demandés au même endroit : le second est posé à côté, et le dit.
    un = mod.create_human_figure(name='Voisin1', style='articule', location_x=20.0, preview=False)
    deux = mod.create_human_figure(name='Voisin2', style='articule', location_x=20.0, preview=False)
    trois = mod.create_human_figure(name='Voisin3', style='articule', location_x=20.0, preview=False)
    checks['second_pose_a_cote'] = 'decale' not in un and un['position'] == [20.0, 0.0] \
        and 'decale' in deux and deux['position'] == [21.2, 0.0] and trois['position'] == [22.4, 0.0]
    rejoue = mod.create_human_figure(name='Voisin2', style='articule', location_x=20.0, preview=False)
    checks['rejeu_ne_deplace_pas'] = rejoue['deja_present'] and rejoue['position'] == [21.2, 0.0]

    # Corps sculpté : la bibliothèque Z-Anatomy est sur cette machine ou non.
    absente = mod.create_human_figure(name='Sans', library_blend='', preview=False) \
        if not Path(mod._Z_ANATOMY_DEFAUT).expanduser().is_file() else None
    if absente is not None:
        checks['sans_bibliotheque_repli_nomme'] = absente['style'] == 'articule' and 'indisponible' in absente['repli']
        print('KLODY_PERSONNAGE_NOTE corps sculpté NON vérifié : Z-Anatomy absente')
    else:
        blocs = {b: len(getattr(bpy.data, b)) for b in mod._BANQUES}
        sc = mod.create_human_figure(name='Sculpte', location_x=-1.0, output_path=f'{tmp}/sculpte.png')
        corps = scene.objects['Sculpte']
        checks['sculpte_ok'] = sc['status'] == 'ok' and sc['style'] == 'sculpte' and 'repli' not in sc
        checks['sculpte_une_piece'] = sc['pieces'] == ['Sculpte'] and len(corps.data.vertices) > 15000
        checks['sculpte_vu'] = sc['apercu']['couverture_pct'] > 12.0
        checks['sculpte_hauteur'] = abs(corps.dimensions.z - 1.80) < 0.01 and abs(corps.location.x + 1.0) < 1e-6
        import bmesh
        bm = bmesh.new(); bm.from_mesh(corps.data)
        ouvertes = sum(1 for e in bm.edges if e.is_boundary); bm.free()
        checks['sculpte_ferme'] = ouvertes < 30
        apres = {b: len(getattr(bpy.data, b)) for b in mod._BANQUES}
        # Restent : 1 objet, 1 maillage, au plus 1 matériau (l'argile, s'il n'existait pas).
        # Aucune plaque, aucun parent, aucune collection.
        checks['chargement_nettoye'] = (apres['objects'] - blocs['objects'], apres['meshes'] - blocs['meshes'],
                                        apres['collections'] - blocs['collections']) == (1, 1, 0) \
            and apres['materials'] - blocs['materials'] in (0, 1)
        complet = mod.create_human_figure(name='Complet', full_anatomy=True, location_x=-2.0, preview=False)
        checks['anatomie_complete_sculptee'] = complet['style'] == 'sculpte'
        checks['anatomie_dite_dans_le_resultat'] = complet['anatomie'].startswith('complète') \
            and 'full_anatomy=true' in mod.create_human_figure(name='Neutre', location_x=-4.0, preview=False)['anatomie']
        checks['anatomie_complete_plus_de_matiere'] = len(scene.objects['Complet'].data.vertices) > len(corps.data.vertices)
        faux = mod.create_human_figure(name='Faux', library_blend=f'{tmp}/absent.blend', preview=False)
        checks['chemin_absent_retombe_sur_la_bibliotheque'] = faux['style'] == 'sculpte'
    # Aperçu d'un personnage nommé : l'autre ne compte pas, et redevient rendu ensuite.
    checks['autres_objets_retablis'] = not any(o.hide_render for o in scene.objects)

    bpy.data.objects.new('Rocher', None)
    scene.collection.objects.link(bpy.data.objects['Rocher'])
    try:
        mod.create_human_figure(name='Rocher', preview=False)
        checks['objet_etranger_refuse'] = False
    except ValueError:
        checks['objet_etranger_refuse'] = True

    for obj in list(scene.objects):
        if obj.type == 'MESH':
            bpy.data.objects.remove(obj, do_unlink=True)
    rien = mod.render_preview(output_path=f'{tmp}/rien.png')
    checks['scene_sans_objet_dit_vide'] = rien['status'] == 'vide'

print('KLODY_PERSONNAGE ' + json.dumps(checks, ensure_ascii=False))
if not all(checks.values()):
    raise SystemExit(1)
