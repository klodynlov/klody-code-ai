"""Outils MCP : personnage humain articulé et aperçu vérifié (personnage_runtime.py)."""
import json
from pathlib import Path

_RUNTIME = Path(__file__).with_name('personnage_runtime.py')
TOOL_NAMES = {'create_human_figure', 'list_human_assets', 'render_preview'}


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
    def create_human_figure(name: str = '', gender: str = 'homme', height_m: float = 0.0,
                            style: str = 'sculpte', age_years: float = 0.0, muscle: float = 0.7,
                            weight: float = 0.5, rig: bool = False, dressed: bool = False,
                            outfit: str = '', skin: str = '', hair: str = '', clothes: list[str] | None = None,
                            full_anatomy: bool = False,
                            location_x: float = 0.0, location_y: float = 0.0,
                            replace: bool = False, output_path: str = '') -> dict:
        """Crée un personnage humain 3D complet : homme, femme ou enfant, corps, mannequin.

        À utiliser pour toute demande « crée un homme / une femme / un enfant / un personnage
        / un humain en 3D » : un seul appel, ne pas écrire de script à la place.
        gender : 'homme', 'femme', 'enfant', 'garçon' ou 'fille'. ENFANT : gender='enfant'
        (8 ans si age_years n'est pas donné) ou age_years < 18 ; il sort toujours habillé,
        à la taille de son âge, en style modulable. Trois styles :
        - 'sculpte' (défaut) : corps d'homme réaliste d'une pièce, muscles modelés, teinte
          argile (Z-Anatomy). Homme adulte seulement. Mannequin neutre par défaut ; si
          l'utilisateur demande l'anatomie complète / les organes génitaux d'un ADULTE :
          full_anatomy=true. Refusé pour un mineur.
        - 'modulable' : corps MPFB/MakeHuman, HOMME OU FEMME, teinte argile, réglable par
          age_years (1-90), muscle (0-1) et weight (0-1, corpulence) ; rig=true ajoute un
          squelette pour le poser. Choisi d'office pour gender='femme', un enfant, une
          personne âgée, mince ou forte.
          HABILLÉ / RÉALISTE : dressed=true donne peau, yeux, cheveux, tenue et chaussures
          par défaut (et passe d'office en 'modulable'). outfit choisit la tenue complète et
          suffit à habiller : 'costume' (veste et cravate, tailleur : homme ou femme
          d'affaires, élégant), 'decontracte' (sweat et jean), 'sport', 'travail'.
          Pour le reste : skin (ex.
          'young_african_female', 'old_asian_male' : âge young|middleage|old, type
          african|asian|caucasian, sexe male|female), hair (ex. 'short02', 'long01',
          'afro01', 'ponytail01'), clothes (liste, ex. ['male_elegantsuit01', 'shoes01']).
          Un morceau de nom suffit s'il est unique ; list_human_assets donne tous les noms.
        - 'articule' : mannequin habillé de 16 pièces géométriques (tête, cou, torse, bras,
          avant-bras, mains, cuisses, jambes, pieds) qui pivotent sur leurs articulations.
        Retire le cube du fichier de démarrage, cadre la vue 3D, rend un aperçu PNG et MESURE
        ce qu'on y voit : le résultat donne `apercu.fichier` et `apercu.couverture_pct` ;
        status 'vide' = rien de visible, à corriger avant de répondre. `repli` dit quand le
        style demandé n'a pas pu être servi. height_m : taille en mètres, 0 = taille de l'âge
        (1,80 m adulte). age_years : 0 = 25 ans, ou 8 pour un enfant. name vide = le genre
        demandé (« Homme », « Femme », « Enfant »…). Un name déjà créé
        est réutilisé tel quel si la demande est identique, et reconstruit si elle diffère.
        """
        # Pas de locals() : dans une fermeture il embarque `send_code` lui-même.
        arguments = {'name': name, 'gender': gender, 'height_m': height_m, 'style': style,
                     'age_years': age_years, 'muscle': muscle, 'weight': weight, 'rig': rig,
                     'dressed': dressed, 'outfit': outfit, 'skin': skin, 'hair': hair, 'clothes': clothes or [],
                     'full_anatomy': full_anatomy, 'location_x': location_x,
                     'location_y': location_y, 'replace': replace, 'output_path': output_path}
        return send_code(make_code('create_human_figure', arguments), strict_json=True)

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True, idempotentHint=True))
    def list_human_assets() -> dict:
        """Liste les peaux, coiffures et vêtements installés pour create_human_figure.

        Renvoie `skins`, `hair` et `clothes` : les noms exacts à passer aux arguments skin,
        hair et clothes. status 'indisponible' = packs absents, seul le corps nu existe.
        """
        return send_code(make_code('list_human_assets', {}), strict_json=True)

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
