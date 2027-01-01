"""Draw the plant on the sign-in page (src/assets/plant-*.webp) as a 3D model.

The plant is an isometric model that mirrors about its centre line: everything except what
stands on that line is built once, on the right, and copied to the left with x and y swapped.

    uv venv -p 3.13 .venv && uv pip install -p .venv bpy==5.3.1 pillow
    .venv/bin/python frontend/art/plant.py            # both themes, as shipped
    .venv/bin/python frontend/art/plant.py day 600 16 # one theme, smaller, for a quick look

It also prints where the sensor marks go; SignInCover.tsx holds those numbers.
"""

import json
import math
import sys
import tempfile
from pathlib import Path

import bpy
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Matrix, Vector
from PIL import Image

OUT = Path(__file__).resolve().parents[1] / "src" / "assets"
SITE = 20.0  # the plot is SITE by SITE; its near corner is (0, 0), its far corner (20, 20)
VIEW = 31.0  # what the square picture spans, in the same units
CENTRE = (10.0, 10.0, 5.0)  # what the camera looks at
MIRROR = Matrix(((0, 1, 0, 0), (1, 0, 0, 0), (0, 0, 1, 0), (0, 0, 0, 1)))

# Steel, slab and accent follow the day and night tokens in src/styles/tpm.css.
# name: (day colour, night colour, metallic, roughness, night glow)
PALETTE = {
    "slab": ("#cbd7e4", "#2c415f", 0.0, 0.7, 0),
    "edge": ("#8fa2b8", "#1b2a42", 0.0, 0.7, 0),
    "pad": ("#e6edf4", "#3a5273", 0.0, 0.8, 0),
    "shell": ("#f4f7fb", "#8196b3", 0.0, 0.42, 0),
    "steel": ("#93a6bc", "#566b88", 0.25, 0.4, 0),
    "dark": ("#54677f", "#33465f", 0.2, 0.5, 0),
    "teal": ("#006b83", "#1f9fb4", 0.0, 0.38, 0),
    "teal2": ("#3f9db0", "#54d6e8", 0.0, 0.4, 0.25),
    "glass": ("#0a3f50", "#ffd98a", 0.0, 0.15, 2.2),
    "lamp": ("#ffffff", "#54d6e8", 0.0, 0.4, 4.0),
}
MATERIALS: dict[str, bpy.types.Material] = {}


def linear(hex_colour: str) -> tuple[float, float, float, float]:
    parts = [int(hex_colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in parts)
    return (r, g, b, 1.0)


def make_materials(theme: str) -> None:
    MATERIALS.clear()
    for name, (day, night, metallic, roughness, glow) in PALETTE.items():
        material = bpy.data.materials.new(name)
        material.use_nodes = True
        shader = material.node_tree.nodes["Principled BSDF"]
        colour = linear(day if theme == "day" else night)
        shader.inputs["Base Color"].default_value = colour
        shader.inputs["Metallic"].default_value = metallic
        shader.inputs["Roughness"].default_value = roughness
        if glow and theme == "night":
            shader.inputs["Emission Color"].default_value = colour
            shader.inputs["Emission Strength"].default_value = glow
        MATERIALS[name] = material


# ---------- shapes ----------


def finish(obj, material: str, bevel: float = 0.0):
    obj.data.materials.clear()
    obj.data.materials.append(MATERIALS[material])
    if bevel:
        modifier = obj.modifiers.new("bevel", "BEVEL")
        modifier.width, modifier.segments, modifier.limit_method = bevel, 3, "ANGLE"
    if obj.type == "MESH":
        bpy.ops.object.shade_smooth_by_angle(angle=math.radians(35))
    return obj


def box(at, size, material: str, bevel: float = 0.05):
    """A box standing on `at` (the centre of its foot)."""
    x, y, z = at
    bpy.ops.mesh.primitive_cube_add(size=1, location=(x, y, z + size[2] / 2))
    obj = bpy.context.object
    obj.scale = size
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    return finish(obj, material, bevel)


def rod(a, b, radius: float, material: str, bevel: float = 0.0, top: float | None = None):
    """A cylinder from a to b; `top` is the radius at b when it tapers."""
    start, end = Vector(a), Vector(b)
    axis = end - start
    bpy.ops.mesh.primitive_cone_add(
        vertices=72 if radius > 0.3 else 24,
        radius1=radius,
        radius2=radius if top is None else top,
        depth=axis.length,
        location=(start + end) / 2,
        rotation=axis.to_track_quat("Z", "Y").to_euler(),
    )
    return finish(bpy.context.object, material, bevel)


def ball(at, radius: float, material: str, squash=(1, 1, 1)):
    bpy.ops.mesh.primitive_uv_sphere_add(segments=72, ring_count=36, radius=radius, location=at)
    obj = bpy.context.object
    obj.scale = squash
    return finish(obj, material)


def ring(at, radius: float, thick: float, material: str, rotation=(0, 0, 0)):
    bpy.ops.mesh.primitive_torus_add(
        major_radius=radius,
        minor_radius=thick,
        major_segments=72,
        minor_segments=10,
        location=at,
        rotation=rotation,
    )
    return finish(bpy.context.object, material)


def pipe(points, radius: float, material: str, bend: float = 0.35):
    """A pipe through the points, with rounded elbows."""
    pts = [Vector(p) for p in points]
    path = [pts[0]]
    for before, corner, after in zip(pts, pts[1:], pts[2:], strict=False):
        r = min(bend, (before - corner).length / 2, (after - corner).length / 2)
        enter = corner + (before - corner).normalized() * r
        leave = corner + (after - corner).normalized() * r
        for i in range(9):
            t = i / 8
            path.append(enter * (1 - t) ** 2 + corner * 2 * t * (1 - t) + leave * t**2)
    path.append(pts[-1])
    curve = bpy.data.curves.new("pipe", "CURVE")
    curve.dimensions, curve.bevel_depth, curve.bevel_resolution = "3D", radius, 6
    curve.use_fill_caps = True
    spline = curve.splines.new("POLY")
    spline.points.add(len(path) - 1)
    for point, where in zip(spline.points, path, strict=True):
        point.co = (*where, 1)
    spline.use_smooth = True
    obj = bpy.data.objects.new("pipe", curve)
    bpy.context.collection.objects.link(obj)
    return finish(obj, material)


# ---------- equipment ----------


def deck(x, y, z, radius: float, hand_rail: bool = True) -> None:
    """A round access platform with its handrail."""
    rod((x, y, z), (x, y, z + 0.09), radius, "steel")
    if hand_rail:
        ring((x, y, z + 0.52), radius - 0.05, 0.028, "dark")
        for i in range(12):
            a = math.tau * i / 12 + math.tau / 24
            px, py = x + (radius - 0.05) * math.cos(a), y + (radius - 0.05) * math.sin(a)
            rod((px, py, z), (px, py, z + 0.52), 0.022, "dark")


def column(x, y, radius: float, height: float, decks, bands=()) -> None:
    rod((x, y, 0), (x, y, 0.22), radius + 0.35, "pad", 0.04)
    rod((x, y, 0.2), (x, y, 1.0), radius + 0.12, "steel", top=radius)
    rod((x, y, 1.0), (x, y, height), radius, "shell")
    ball((x, y, height), radius, "shell", (1, 1, 0.6))
    for z in bands:
        rod((x, y, z), (x, y, z + 0.34), radius + 0.02, "teal")
    for z in decks:
        deck(x, y, z, radius + 0.55)
    rod((x, y, height), (x, y, height + radius * 0.6 + 0.35), radius * 0.2, "steel")


def sphere_tank(x, y, radius: float) -> None:
    middle = radius + 1.05
    rod((x, y, 0), (x, y, 0.15), radius + 0.25, "pad", 0.04)
    ball((x, y, middle), radius, "shell")
    ring((x, y, middle), radius + 0.01, 0.06, "teal")
    for i in range(8):
        a = math.tau * i / 8 + math.tau / 16
        px, py = x + radius * 0.97 * math.cos(a), y + radius * 0.97 * math.sin(a)
        rod((px, py, 0.1), (px, py, middle), 0.085, "steel")
    deck(x, y, middle + radius - 0.06, 0.55)


def storage_tank(x, y, radius: float, height: float) -> None:
    rod((x, y, 0), (x, y, 0.15), radius + 0.35, "pad", 0.04)
    rod((x, y, 0.1), (x, y, height), radius, "shell")
    rod((x, y, height), (x, y, height + 0.4), radius + 0.03, "shell", top=0.25)
    rod((x, y, height - 0.62), (x, y, height - 0.3), radius + 0.02, "teal")
    ring((x, y, height), radius + 0.02, 0.05, "steel")
    ring((x, y, height + 0.42), radius - 0.02, 0.025, "dark")
    for i in range(20):
        a = math.tau * i / 20
        px, py = x + (radius - 0.02) * math.cos(a), y + (radius - 0.02) * math.sin(a)
        rod((px, py, height), (px, py, height + 0.42), 0.02, "dark")
    rod((x, y, height + 0.3), (x, y, height + 0.6), 0.2, "steel")
    for i in range(15):  # the stair winds up the side that faces the viewer
        a = math.radians(188 + i * 5.4)
        px, py = x + (radius + 0.17) * math.cos(a), y + (radius + 0.17) * math.sin(a)
        step = box((px, py, 0.2 + i * (height - 0.25) / 14), (0.34, 0.22, 0.06), "dark", 0)
        step.rotation_euler.z = a


def compressor_train(x, y) -> None:
    """Motor, gearbox and compressor on one skid, along x: the machine the platform watches."""
    box((x + 3.35, y, 0), (7.5, 2.9, 0.16), "pad", 0.04)
    box((x + 3.35, y, 0.16), (6.9, 2.1, 0.3), "dark", 0.05)
    z = 1.42
    # motor
    box((x + 1.15, y, 0.46), (1.7, 1.3, 0.35), "steel")
    rod((x + 0.15, y, z), (x + 2.15, y, z), 0.8, "teal", 0.08)
    for i in range(7):
        cx = x + 0.45 + i * 0.235
        rod((cx, y, z), (cx + 0.07, y, z), 0.87, "teal")
    rod((x - 0.05, y, z), (x + 0.16, y, z), 0.62, "dark", 0.04)
    box((x + 1.15, y, z + 0.72), (0.8, 0.6, 0.36), "steel")
    # coupling guard and gearbox
    rod((x + 2.1, y, z), (x + 2.75, y, z), 0.27, "steel")
    box((x + 3.25, y, 0.46), (1.05, 1.5, 1.55), "shell", 0.1)
    rod((x + 3.7, y, z), (x + 4.35, y, z), 0.27, "steel")
    # compressor casing
    box((x + 5.4, y, 0.46), (1.6, 1.3, 0.35), "steel")
    rod((x + 4.35, y, z), (x + 6.5, y, z), 0.9, "shell", 0.1)
    for cx in (x + 4.5, x + 6.15):
        rod((cx, y, z), (cx + 0.2, y, z), 1.05, "steel", 0.03)
    rod((x + 6.45, y, z), (x + 6.75, y, z), 0.5, "dark", 0.05)
    for cx in (x + 4.98, x + 5.87):  # suction and discharge nozzles
        rod((cx, y, z + 0.8), (cx, y, z + 1.12), 0.3, "steel", 0.02)


def pipe_rack(y, start: float, end: float) -> None:
    """A rack along x, with its pipes."""
    bents = [start + i * (end - start) / 6 for i in range(7)]
    for x in bents:
        for side in (-0.62, 0.62):
            rod((x, y + side, 0), (x, y + side, 2.05), 0.075, "steel")
        box((x, y, 1.5), (0.14, 1.4, 0.14), "steel", 0)
        box((x, y, 2.02), (0.14, 1.4, 0.14), "steel", 0)
    for side in (-0.62, 0.62):
        box(((start + end) / 2, y + side, 1.93), (end - start, 0.09, 0.09), "steel", 0)


def air_cooler(x, y) -> None:
    """A fin-fan cooler on top of the rack."""
    box((x, y, 2.55), (2.5, 1.7, 0.42), "shell", 0.05)
    for side in (-0.62, 0.62):
        rod((x + side, y, 2.97), (x + side, y, 3.1), 0.55, "steel", 0.02)
        rod((x + side, y, 3.08), (x + side, y, 3.115), 0.46, "dark")
        rod((x + side, y, 3.1), (x + side, y, 3.16), 0.12, "shell")
        for i in range(3):
            blade = box((x + side, y, 3.11), (0.84, 0.1, 0.025), "steel", 0)
            blade.rotation_euler.z = math.pi * i / 3
    for dx in (-1.1, 1.1):
        for dy in (-0.62, 0.62):
            rod((x + dx, y + dy, 2.05), (x + dx, y + dy, 2.6), 0.06, "steel")


def drum(x, y, length: float, radius: float, z: float) -> None:
    """A horizontal vessel or exchanger along x."""
    rod((x, y, z), (x + length, y, z), radius, "shell")
    for end in (x, x + length):
        ball((end, y, z), radius, "shell", (0.5, 1, 1))
    for cx in (x + length * 0.2, x + length * 0.8):
        box((cx, y, 0.0), (0.3, radius * 1.5, z - radius * 0.6), "steel", 0.03)
        rod((cx - 0.05, y, z), (cx + 0.05, y, z), radius + 0.03, "teal")


def heater(x, y) -> None:
    """A fired heater and its stack."""
    box((x, y, 0), (2.5, 2.5, 0.16), "pad", 0.04)
    for dx in (-0.8, 0.8):
        for dy in (-0.8, 0.8):
            rod((x + dx, y + dy, 0), (x + dx, y + dy, 0.7), 0.1, "dark")
    box((x, y, 0.6), (2.0, 2.0, 2.3), "shell", 0.06)
    for z in (1.1, 1.75, 2.4):
        box((x, y, z), (2.06, 2.06, 0.1), "steel", 0.02)
    bpy.ops.mesh.primitive_cone_add(
        vertices=4, radius1=1.38, radius2=0.52, depth=0.9, location=(x, y, 3.35)
    )
    hood = bpy.context.object
    hood.rotation_euler.z = math.pi / 4
    finish(hood, "steel", 0.03)
    rod((x, y, 3.7), (x, y, 7.6), 0.42, "shell", top=0.34)
    for z in (6.5, 7.1):
        rod((x, y, z), (x, y, z + 0.28), 0.385, "teal")
    deck(x, y, 5.0, 0.78)


def control_building(x, y) -> None:
    box((x, y, 0), (4.3, 4.3, 0.16), "pad", 0.04)
    box((x, y, 0.16), (3.5, 3.5, 1.45), "shell", 0.08)
    box((x, y, 0.72), (3.54, 3.54, 0.5), "glass", 0.02)
    for i in range(6):
        for side in (-1, 1):
            d = -1.4 + i * 0.56
            box((x + d, y + side * 1.76, 0.68), (0.07, 0.06, 0.58), "shell", 0)
            box((x + side * 1.76, y + d, 0.68), (0.06, 0.07, 0.58), "shell", 0)
    box((x, y, 1.6), (3.8, 3.8, 0.16), "teal", 0.04)
    box((x, y, 1.76), (3.3, 3.3, 0.05), "slab", 0.02)
    box((x + 0.55, y + 0.55, 1.8), (1.1, 1.1, 0.5), "steel", 0.05)
    rod((x + 0.55, y + 0.55, 2.3), (x + 0.55, y + 0.55, 2.35), 0.4, "dark")


# ---------- the site ----------


def build() -> dict[str, tuple[float, float, float]]:
    """Build the plant; returns the points that carry a sensor mark, for the right half."""
    half = SITE / 2
    box((half, half, -0.35), (SITE, SITE, 0.35), "slab", 0.12)
    box((half, half, -0.75), (SITE, SITE, 0.4), "edge", 0.12)
    # On the centre line.
    control_building(3.2, 3.2)
    column(14.4, 14.4, 1.3, 11.9, (3.6, 6.2, 8.8), (10.3,))
    column(9.3, 9.3, 0.95, 3.6, (3.0,), (2.2,))
    ball((14.4, 14.4, 13.05), 0.14, "lamp")

    shared = set(bpy.data.objects)
    # To the right of it.
    compressor_train(7.2, 2.6)
    storage_tank(17.3, 3.1, 2.1, 2.7)
    sphere_tank(17.4, 8.7, 1.65)
    heater(18.0, 13.6)
    column(13.4, 9.9, 0.75, 7.4, (3.2, 5.4), (6.5,))
    drum(10.9, 7.6, 2.6, 0.55, 1.15)
    pipe_rack(5.5, 6.6, 19.4)
    air_cooler(9.8, 5.5)
    for side, radius, material in (
        (-0.42, 0.12, "shell"),
        (-0.12, 0.1, "teal2"),
        (0.14, 0.1, "shell"),
        (0.42, 0.13, "steel"),
    ):
        pipe([(5.5 + side, 5.5 + side, 2.28), (20.0, 5.5 + side, 2.28)], radius, material)
        pipe(
            [(5.9, 5.5 + side, 1.76), (19.7, 5.5 + side, 1.76), (19.7, 5.5 + side, 0)],
            radius * 0.85,
            "shell" if material == "teal2" else material,
        )
    # Suction and discharge, from the compressor to the rack.
    pipe(
        [(12.18, 2.6, 2.5), (12.18, 2.6, 3.3), (12.18, 5.1, 3.3), (12.18, 5.1, 2.3)], 0.19, "teal2"
    )
    pipe(
        [(13.07, 2.6, 2.5), (13.07, 2.6, 2.95), (13.07, 5.9, 2.95), (13.07, 5.9, 2.3)],
        0.19,
        "shell",
    )
    # Rack to sphere, drum and columns.
    pipe([(17.4, 5.9, 2.3), (17.4, 5.9, 2.9), (17.4, 7.3, 2.9)], 0.13, "steel")
    pipe([(12.2, 5.9, 2.3), (12.2, 5.9, 2.8), (12.2, 7.6, 2.8), (12.2, 7.6, 1.6)], 0.13, "teal2")
    pipe(
        [(13.4, 7.6, 1.15), (14.5, 7.6, 1.15), (14.5, 9.9, 1.15), (13.9, 9.9, 1.15)], 0.12, "steel"
    )
    pipe(
        [(13.4, 9.9, 8.1), (13.4, 9.9, 8.5), (14.4, 9.9, 8.5), (14.4, 9.9, 2.0), (14.4, 13.2, 2.0)],
        0.13,
        "steel",
    )
    pipe(
        [(14.4, 13.3, 7.6), (16.1, 13.3, 7.6), (16.1, 13.3, 2.2), (17.1, 13.3, 2.2)], 0.15, "teal2"
    )
    pipe([(14.4, 14.0, 12.4), (15.9, 12.9, 12.4), (15.9, 12.9, 3.0)], 0.15, "steel")
    pipe([(10.1, 9.3, 1.9), (13.1, 9.3, 1.9)], 0.13, "teal2")
    for x, y in ((6.0, 0.7), (11.0, 0.7), (16.0, 0.7), (19.3, 11.0)):  # area lighting
        rod((x, y, 0), (x, y, 1.5), 0.045, "dark")
        ball((x, y, 1.55), 0.12, "lamp")
    for obj in [o for o in bpy.data.objects if o not in shared]:
        twin = obj.copy()
        twin.matrix_world = MIRROR @ obj.matrix_basis
        bpy.context.collection.objects.link(twin)
    return {
        "motor": (8.35, 2.6, 2.5),
        "compressor": (12.62, 2.6, 2.45),
        "tank": (17.3, 3.1, 3.35),
        "sphere": (17.4, 8.7, 4.45),
        "column": (13.4, 9.9, 8.3),
        "heater": (18.0, 13.6, 7.7),
    }


def light(theme: str) -> None:
    day = theme == "day"
    world = bpy.data.worlds.new("sky")
    world.use_nodes = True
    sky = world.node_tree.nodes["Background"]
    sky.inputs[0].default_value = linear("#eaf2fb" if day else "#7d97bd")
    sky.inputs[1].default_value = 0.55 if day else 0.42
    bpy.context.scene.world = world
    for name, angle, power, colour, size in (
        ("sun", (48, 0, -8), 2.1 if day else 1.6, "#fff6e8" if day else "#d3e3fb", 7),
        ("fill", (60, 0, -95), 0.35, "#dcecff" if day else "#54d6e8", 30),
    ):
        lamp = bpy.data.lights.new(name, "SUN")
        lamp.energy, lamp.angle = power, math.radians(size)
        lamp.color = linear(colour)[:3]
        obj = bpy.data.objects.new(name, lamp)
        obj.rotation_euler = [math.radians(a) for a in angle]
        bpy.context.collection.objects.link(obj)


def render(theme: str, pixels: int, samples: int) -> dict[str, list[float]]:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    make_materials(theme)
    marks = build()
    light(theme)
    scene = bpy.context.scene
    eye = bpy.data.cameras.new("eye")
    eye.type, eye.ortho_scale, eye.clip_end = "ORTHO", VIEW, 200
    camera = bpy.data.objects.new("eye", eye)
    camera.location = Vector(CENTRE) - Vector((1, 1, -1)).normalized() * 60
    camera.rotation_euler = (math.atan(math.sqrt(2)), 0, -math.pi / 4)
    scene.collection.objects.link(camera)
    scene.camera = camera
    scene.render.engine = "CYCLES"
    scene.cycles.samples, scene.cycles.use_denoising = samples, True
    scene.render.resolution_x = scene.render.resolution_y = pixels
    scene.render.film_transparent = True
    scene.view_settings.view_transform = "Standard"
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    with tempfile.TemporaryDirectory() as folder:
        scene.render.filepath = str(Path(folder) / "plant.png")
        bpy.ops.render.render(write_still=True)
        OUT.mkdir(exist_ok=True)
        Image.open(scene.render.filepath).save(
            OUT / f"plant-{theme}.webp", quality=86, alpha_quality=90, method=6
        )
    bpy.context.view_layer.update()
    places = {k: world_to_camera_view(scene, camera, Vector(v)) for k, v in marks.items()}
    return {k: [round(p.x * 1000, 1), round((1 - p.y) * 1000, 1)] for k, p in places.items()}


if __name__ == "__main__":
    wanted = [sys.argv[1]] if len(sys.argv) > 1 else ["day", "night"]
    size = int(sys.argv[2]) if len(sys.argv) > 2 else 1600
    quality = int(sys.argv[3]) if len(sys.argv) > 3 else 64
    for each in wanted:
        places = render(each, size, quality)
    print(json.dumps(places))
