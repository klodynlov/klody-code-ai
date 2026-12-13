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
        fin = mod.create_human_figure(name='Fin', style='modulable', weight=0.1, location_x=4.0, preview=False)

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
        checks['remplacement_retire_squelette_et_corps'] = 'Pose_corps' not in bpy.data.objects \
            and scene.objects['Pose'].type == 'EMPTY'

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
