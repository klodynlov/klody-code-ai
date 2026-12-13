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
    r = mod.create_human_figure(output_path=f'{tmp}/homme.png')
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
    r2 = mod.create_human_figure(output_path=f'{tmp}/homme.png')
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
