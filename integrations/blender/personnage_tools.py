"""Outils MCP : personnage humain articulé et aperçu vérifié (personnage_runtime.py)."""
import json
from pathlib import Path

_RUNTIME = Path(__file__).with_name('personnage_runtime.py')
TOOL_NAMES = {'create_human_figure', 'render_preview'}


def make_code(operation, arguments):
    if operation not in TOOL_NAMES:
        raise ValueError('Unknown figure operation')
    # Un littéral JSON garde noms et chemins à l'état de données.
    payload = repr(json.dumps(arguments, ensure_ascii=False))
    return (_RUNTIME.read_text() + '\nimport json\n'
            + f'result = {operation}(**json.loads({payload}))\n')


def register(mcp, send_code=None):
    from mcp.types import ToolAnnotations

    if send_code is None:
        from blmcp.tools_helpers.connection import send_code

    @mcp.tool(annotations=ToolAnnotations(destructiveHint=False, idempotentHint=True))
    def create_human_figure(name: str = 'Homme', gender: str = 'homme', height_m: float = 1.80,
                            location_x: float = 0.0, location_y: float = 0.0,
                            replace: bool = False, output_path: str = '') -> dict:
        """Crée un personnage humain 3D complet et articulé : homme ou femme, bonhomme, mannequin.

        À utiliser pour toute demande « crée un homme / une femme / un personnage / un humain
        en 3D ». Construit en un appel tête (visage, cheveux), cou, torse, bassin, bras,
        avant-bras, mains, cuisses, jambes et pieds, aux proportions réelles, chaque pièce
        pivotant autour de son articulation. Retire le cube du fichier de démarrage, cadre
        la vue 3D, rend un aperçu PNG et MESURE ce qu'on y voit.
        gender : 'homme' ou 'femme'. height_m : taille en mètres. Un name déjà créé est
        réutilisé (replace=true le reconstruit). Le résultat donne `apercu.fichier` (chemin
        de l'image) et `apercu.couverture_pct` : status 'vide' = rien de visible, à corriger
        avant de répondre. Pour modifier ensuite une pièce (pose, couleur), execute_blender_code
        sur les objets nommés dans `pieces`.
        """
        # Pas de locals() : dans une fermeture il embarque `send_code` lui-même.
        arguments = {'name': name, 'gender': gender, 'height_m': height_m,
                     'location_x': location_x, 'location_y': location_y,
                     'replace': replace, 'output_path': output_path}
        return send_code(make_code('create_human_figure', arguments), strict_json=True)

    @mcp.tool(annotations=ToolAnnotations(destructiveHint=False, idempotentHint=True))
    def render_preview(output_path: str = '', object_names: list[str] | None = None,
                       use_scene_camera: bool = False, size_px: int = 900) -> dict:
        """Rend un aperçu PNG CADRÉ de la scène et vérifie que les objets y sont visibles.

        À appeler après toute création ou modification, avant de dire que c'est fait :
        la caméra est placée automatiquement face aux objets (object_names, ou toute la
        scène), avec son propre éclairage, sans rien modifier à la scène. Renvoie `fichier`
        et `couverture_pct` (part de l'image couverte par les objets). status 'vide' =
        image sans objet : ne pas annoncer de réussite, corriger puis rappeler.
        use_scene_camera=true rend depuis la caméra de la scène, telle qu'elle est.
        """
        arguments = {'output_path': output_path, 'object_names': object_names or [],
                     'use_scene_camera': use_scene_camera, 'size_px': size_px}
        return send_code(make_code('render_preview', arguments), strict_json=True)
