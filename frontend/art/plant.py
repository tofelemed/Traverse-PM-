"""Draw the picture on the sign-in page (src/assets/plant-*.webp) as a 3D scene.

A compressor seen from its end, with the plant rising behind it. The scene mirrors about its
centre line: what stands off that line is built once, on the right, and copied to the left.

    uv venv -p 3.13 .venv && uv pip install -p .venv bpy==5.3.1 pillow numpy
    .venv/bin/python frontend/art/plant.py            # both themes, as shipped
    .venv/bin/python frontend/art/plant.py night 700 24 # one theme, smaller, for a quick look
"""

import math
import random
import sys
import tempfile
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix, Vector
from PIL import Image, ImageFilter

OUT = Path(__file__).resolve().parents[1] / "src" / "assets"
MIRROR = Matrix.Diagonal((-1, 1, 1, 1))
AXIS = 2.25  # height of the compressor's shaft
TAU = math.tau

# name: (day colour, night colour, metallic, roughness)
PALETTE = {
    "steel": ("#c3ced9", "#8d9db0", 1.0, 0.3),
    "satin": ("#dfe6ee", "#a9b8c9", 1.0, 0.42),
    "dark": ("#6d7f93", "#2b3a4e", 0.9, 0.38),
    "paint": ("#e3eaf2", "#43566f", 0.0, 0.38),
    "black": ("#3a4a5d", "#111a28", 0.4, 0.45),
    "teal": ("#006b83", "#0b7f95", 0.35, 0.3),
    "floor": ("#aebccb", "#0e1726", 0.0, 0.22),
}
# name: (colour, day strength, night strength)
LAMPS = {
    "white": ("#eaf6ff", 2.0, 16.0),
    "warm": ("#ffd7a0", 1.2, 14.0),
    "cyan": ("#54d6e8", 1.2, 7.0),
}
# What distance fades to: the pane's own colour at night and by day (surface-raised in tpm.css).
FOG = {"day": "#e8eef5", "night": "#14233a"}
MATERIALS: dict[str, bpy.types.Material] = {}
MESHES: dict[tuple, bpy.types.Mesh] = {}


def linear(hex_colour: str) -> tuple[float, float, float, float]:
    parts = [int(hex_colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in parts)
    return (r, g, b, 1.0)


def make_materials(day: bool) -> None:
    MATERIALS.clear()
    MESHES.clear()
    for name, (by_day, by_night, metallic, roughness) in PALETTE.items():
        material = bpy.data.materials.new(name)
        material.use_nodes = True
        nodes, links = material.node_tree.nodes, material.node_tree.links
        shader = nodes["Principled BSDF"]
        shader.inputs["Base Color"].default_value = linear(by_day if day else by_night)
        shader.inputs["Metallic"].default_value = metallic
        # Worn metal and damp concrete: the gloss varies a little from place to place.
        noise, spread = nodes.new("ShaderNodeTexNoise"), nodes.new("ShaderNodeMapRange")
        where = nodes.new("ShaderNodeNewGeometry")
        noise.inputs["Scale"].default_value = 0.35 if name == "floor" else 2.2
        noise.inputs["Detail"].default_value = 6
        wide = 0.2 if name == "floor" else 0.09
        spread.inputs["To Min"].default_value = max(0.05, roughness - wide)
        spread.inputs["To Max"].default_value = roughness + wide
        links.new(where.outputs["Position"], noise.inputs["Vector"])
        links.new(noise.outputs["Fac"], spread.inputs["Value"])
        links.new(spread.outputs["Result"], shader.inputs["Roughness"])
        MATERIALS[name] = material
    for name, (colour, by_day, by_night) in LAMPS.items():
        material = bpy.data.materials.new(name)
        material.use_nodes = True
        shader = material.node_tree.nodes["Principled BSDF"]
        shader.inputs["Base Color"].default_value = linear(colour)
        shader.inputs["Emission Color"].default_value = linear(colour)
        shader.inputs["Emission Strength"].default_value = by_day if day else by_night
        MATERIALS[name] = material


# ---------- shapes ----------


def unit(kind: str, material: str) -> bpy.types.Mesh:
    """One shared mesh for each small shape and material, scaled where it is used."""
    if (kind, material) not in MESHES:
        if kind == "rod":
            bpy.ops.mesh.primitive_cylinder_add(vertices=40, radius=1, depth=1)
        elif kind == "ball":
            bpy.ops.mesh.primitive_uv_sphere_add(segments=32, ring_count=16, radius=1)
        else:
            bpy.ops.mesh.primitive_cube_add(size=1)
        obj = bpy.context.object
        obj.data.materials.append(MATERIALS[material])
        if kind != "box":
            bpy.ops.object.shade_smooth_by_angle(angle=math.radians(40))
        MESHES[kind, material] = obj.data
        bpy.data.objects.remove(obj)
    return MESHES[kind, material]


def place(kind: str, material: str, at, scale, turn=None):
    obj = bpy.data.objects.new(kind, unit(kind, material))
    obj.location, obj.scale = at, scale
    if turn is not None:
        obj.rotation_euler = turn
    bpy.context.collection.objects.link(obj)
    return obj


def rod(a, b, radius: float, material: str):
    start, end = Vector(a), Vector(b)
    axis = end - start
    turn = axis.to_track_quat("Z", "Y").to_euler()
    return place("rod", material, (start + end) / 2, (radius, radius, axis.length), turn)


def box(at, size, material: str):
    """A box centred on `at`."""
    return place("box", material, at, size)


def ball(at, radius: float, material: str, squash=(1, 1, 1)):
    return place("ball", material, at, [radius * s for s in squash])


def turned(profile, material: str, at=(0, 0, 0), along: str = "y", bevel: float = 0.02):
    """A lathe-turned part: (position along the axis, radius) pairs, revolved."""
    steps = 128
    verts, faces = [], []
    for where, radius in profile:
        for i in range(steps):
            a = TAU * i / steps
            u, v = radius * math.cos(a), radius * math.sin(a)
            verts.append((u, where, v) if along == "y" else (u, v, where))
    for r in range(len(profile) - 1):
        for i in range(steps):
            j = (i + 1) % steps
            p, q = r * steps, (r + 1) * steps
            faces.append((p + i, p + j, q + j, q + i))
    mesh = bpy.data.meshes.new("turned")
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    mesh.materials.append(MATERIALS[material])
    obj = bpy.data.objects.new("turned", mesh)
    obj.location = at
    bpy.context.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.mesh.normals_make_consistent(inside=False)
    bpy.ops.object.mode_set(mode="OBJECT")
    if bevel:
        modifier = obj.modifiers.new("bevel", "BEVEL")
        modifier.width, modifier.segments = bevel, 3
        modifier.limit_method, modifier.angle_limit = "ANGLE", math.radians(40)
    bpy.ops.object.shade_smooth_by_angle(angle=math.radians(35))
    obj.select_set(False)
    return obj


def pipe(points, radius: float, material: str, bend: float = 0.5):
    """A pipe through the points, with rounded elbows."""
    pts = [Vector(p) for p in points]
    path = [pts[0]]
    for before, corner, after in zip(pts, pts[1:], pts[2:], strict=False):
        r = min(bend, (before - corner).length / 2, (after - corner).length / 2)
        enter = corner + (before - corner).normalized() * r
        leave = corner + (after - corner).normalized() * r
        for i in range(13):
            t = i / 12
            path.append(enter * (1 - t) ** 2 + corner * 2 * t * (1 - t) + leave * t**2)
    path.append(pts[-1])
    curve = bpy.data.curves.new("pipe", "CURVE")
    curve.dimensions, curve.bevel_depth, curve.bevel_resolution = "3D", radius, 8
    curve.use_fill_caps = True
    spline = curve.splines.new("POLY")
    spline.points.add(len(path) - 1)
    for point, where in zip(spline.points, path, strict=True):
        point.co = (*where, 1)
    spline.use_smooth = True
    curve.materials.append(MATERIALS[material])
    obj = bpy.data.objects.new("pipe", curve)
    bpy.context.collection.objects.link(obj)
    return obj


def bolts(y: float, ring: float, count: int, size: float, material: str = "steel") -> None:
    """A ring of bolts on the compressor's end, facing the viewer."""
    for i in range(count):
        a = TAU * (i + 0.5) / count
        x, z = ring * math.cos(a), AXIS + ring * math.sin(a)
        rod((x, y, z), (x, y - size * 1.1, z), size, material)
        rod((x, y - size, z), (x, y - size * 1.9, z), size * 0.55, "satin")


def flange(a, b, radius: float) -> None:
    """A bolted pair of flanges between a and b."""
    start, end = Vector(a), Vector(b)
    axis = (end - start).normalized()
    middle = (start + end) / 2
    for side in (-1, 1):
        rod(middle + axis * side * 0.015, middle + axis * side * 0.11, radius, "steel")
    across = axis.orthogonal().normalized()
    for i in range(12):
        spoke = Matrix.Rotation(TAU * i / 12, 3, axis) @ across * radius * 0.84
        rod(middle + spoke - axis * 0.17, middle + spoke + axis * 0.17, 0.032, "dark")


# ---------- the compressor ----------


def compressor() -> None:
    """Everything here stands on the centre line, so it is symmetric as built."""
    at = (0, 0, AXIS)
    turned([(0.2, 0.0), (0.2, 1.5), (4.4, 1.5), (4.4, 0.0)], "paint", at, bevel=0.06)
    for y in (1.3, 2.5, 3.7):
        turned([(y, 1.4), (y, 1.6), (y + 0.22, 1.6), (y + 0.22, 1.4)], "dark", at, bevel=0.03)
    # End cover: stepped rings down to the bearing housing.
    turned([(0.3, 0.0), (0.3, 1.78), (-0.02, 1.78), (-0.02, 1.42), (0.06, 1.42)], "satin", at)
    turned([(0.1, 1.44), (-0.12, 1.3), (-0.12, 1.02), (0.0, 0.98)], "dark", at, bevel=0.03)
    turned([(0.0, 1.0), (-0.2, 0.98), (-0.2, 0.74), (-0.3, 0.7)], "steel", at)
    turned([(-0.2, 0.72), (-0.62, 0.66), (-0.7, 0.58), (-0.7, 0.4)], "satin", at, bevel=0.04)
    turned([(-0.68, 0.42), (-0.62, 0.38), (-0.62, 0.0)], "black", at)
    turned([(-0.6, 0.2), (-0.86, 0.19), (-0.9, 0.15), (-0.9, 0.0)], "steel", at)
    turned([(-0.69, 0.47), (-0.725, 0.47), (-0.725, 0.435), (-0.69, 0.435)], "cyan", at, bevel=0)
    bolts(-0.02, 1.6, 32, 0.06)
    bolts(-0.12, 1.16, 20, 0.05)
    bolts(-0.2, 0.86, 16, 0.04)
    bolts(-0.7, 0.53, 12, 0.026)
    for i in range(12):  # stiffening ribs between the rings
        a = TAU * i / 12
        rib = box(
            (1.21 * math.cos(a), -0.1, AXIS + 1.21 * math.sin(a)), (0.34, 0.14, 0.045), "satin"
        )
        rib.rotation_euler.y = -a
    # Skid
    box((0, 2.0, 0.16), (5.2, 6.2, 0.32), "black")
    box((0, -1.06, 0.2), (5.2, 0.1, 0.4), "dark")
    box((0, 2.0, 0.5), (3.0, 4.2, 0.4), "dark")
    box((0, -1.115, 0.33), (4.6, 0.02, 0.025), "cyan")


def compressor_side() -> None:
    """The right-hand side of the machine."""
    # split line of the casing, with its bolts
    box((1.72, 2.3, AXIS), (0.56, 3.9, 0.26), "satin")
    for i in range(8):
        y = 0.62 + i * 0.48
        rod((1.84, y, AXIS + 0.1), (1.84, y, AXIS + 0.33), 0.075, "steel")
        rod((1.84, y, AXIS + 0.3), (1.84, y, AXIS + 0.4), 0.045, "dark")
    for y in (0.7, 3.6):
        box((1.45, y, 1.1), (0.7, 0.5, 1.5), "dark")
    # process pipe: out of the top, over to the rack
    start = (0.82, 1.9, AXIS + 1.1)
    rod(start, (0.82, 1.9, 4.05), 0.5, "paint")
    flange((0.82, 1.9, 3.95), (0.82, 1.9, 4.15), 0.68)
    pipe([(0.82, 1.9, 4.1), (0.82, 1.9, 5.5), (6.0, 1.9, 5.5)], 0.42, "satin", 0.95)
    flange((2.9, 1.9, 5.5), (3.1, 1.9, 5.5), 0.6)
    rod((3.5, 1.9, 5.5), (4.2, 1.9, 5.5), 0.56, "teal")  # valve
    rod((3.85, 1.9, 5.5), (3.85, 1.9, 6.35), 0.12, "steel")
    rod((3.85, 1.9, 6.2), (3.85, 1.9, 6.75), 0.27, "dark")
    rod((3.85, 1.9, 6.72), (3.85, 1.9, 6.78), 0.3, "steel")
    # lube oil lines and the instrument panel
    for k, (r, mat) in enumerate(((0.075, "steel"), (0.05, "satin"), (0.05, "steel"))):
        x = 2.12 + k * 0.17
        high = 1.5 - k * 0.16
        pipe([(1.3, 1.1, high), (x, 1.1, high), (x, -0.5, high), (x, -0.5, 0.3)], r, mat, 0.2)
    rod((2.55, -0.75, 0.3), (2.55, -0.75, 1.55), 0.05, "steel")
    box((2.55, -0.8, 1.85), (0.62, 0.16, 0.66), "black")
    box((2.55, -0.885, 1.92), (0.46, 0.012, 0.34), "cyan")
    for i in range(3):
        ball((2.38 + i * 0.17, -0.885, 1.64), 0.03, "white")


# ---------- the plant behind ----------


def lamp_rail(x, y, z, radius: float, count: int, kind: str) -> None:
    for i in range(count):
        a = TAU * i / count + 0.3
        ball((x + radius * math.cos(a), y + radius * math.sin(a), z), 0.07, kind)


def deck(x, y, z, radius: float) -> None:
    rod((x, y, z), (x, y, z + 0.14), radius, "dark")
    for height in (0.55, 1.05):
        turned(
            [(0, radius - 0.06), (0.035, radius - 0.03), (0.07, radius - 0.06),
             (0.035, radius - 0.09)],
            "steel", (x, y, z + height), "z", 0,
        )  # fmt: skip
    for i in range(18):
        a = TAU * i / 18
        px, py = x + (radius - 0.06) * math.cos(a), y + (radius - 0.06) * math.sin(a)
        rod((px, py, z), (px, py, z + 1.05), 0.025, "steel")
    for i in range(8):
        a = TAU * i / 8 + 0.2
        px, py = x + (radius - 0.2) * math.cos(a), y + (radius - 0.2) * math.sin(a)
        ball((px, py, z - 0.1), 0.075, "warm" if i % 2 else "white")


def column(x, y, radius: float, height: float, decks) -> None:
    rod((x, y, 0), (x, y, 1.6), radius * 1.12, "dark")
    rod((x, y, 1.6), (x, y, height), radius, "paint")
    ball((x, y, height), radius, "paint", (1, 1, 0.55))
    for z in decks:
        deck(x, y, z, radius + 0.85)
        rod((x, y, z - 1.0), (x, y, z - 0.75), radius + 0.05, "steel")
    rod((x, y, height - 1.5), (x, y, height - 1.1), radius + 0.03, "teal")
    for dx in (-0.22, 0.22):  # ladder, towards the viewer
        rod((x + dx, y - radius - 0.2, 1), (x + dx, y - radius - 0.2, height), 0.035, "steel")
    for i in range(int((height - 1) / 0.45)):
        z = 1.2 + i * 0.45
        rod((x - 0.22, y - radius - 0.2, z), (x + 0.22, y - radius - 0.2, z), 0.022, "steel")
    rod((x, y, height), (x, y, height + radius * 0.55 + 0.9), radius * 0.16, "steel")


def sphere_tank(x, y, radius: float) -> None:
    middle = radius + 2.4
    ball((x, y, middle), radius, "paint")
    turned([(-0.1, radius), (-0.1, radius + 0.14), (0.1, radius + 0.14), (0.1, radius)],
           "teal", (x, y, middle), "z")  # fmt: skip
    for i in range(10):
        a = TAU * i / 10
        px, py = x + radius * 0.98 * math.cos(a), y + radius * 0.98 * math.sin(a)
        rod((px, py, 0), (px, py, middle), 0.16, "steel")
    deck(x, y, middle + radius - 0.1, 1.1)


def rack(x: float) -> None:
    """The pipe rack on the right, running away from the viewer."""
    dice = random.Random(4)
    levels = (3.3, 4.7, 6.2)
    for y in range(-8, 44, 4):
        for dx in (-1.3, 1.3):
            box((x + dx, y, 3.5), (0.2, 0.26, 7.0), "dark")
        for z in levels:
            box((x, y, z), (2.9, 0.24, 0.24), "dark")
        box((x - 1.3, y, 2.98), (0.5, 0.1, 0.06), "white")
        box((x - 1.3, y, 5.9), (0.3, 0.1, 0.05), "warm")
        rod((x - 1.3, y, 0.6), (x - 1.3, y + 4, 3.1), 0.045, "dark")
    for z in levels:
        for dx in (-1.3, 1.3):
            box((x + dx, 16, z), (0.14, 50, 0.2), "dark")
        across = -1.05
        while across < 1.05:
            radius = dice.choice((0.11, 0.14, 0.19, 0.25))
            kind = dice.choice(("satin", "satin", "steel", "paint", "teal"))
            rod(
                (x + across + radius, -9, z + 0.12 + radius),
                (x + across + radius, 42, z + 0.12 + radius),
                radius,
                kind,
            )
            for y in range(-6, 40, 9):
                rod(
                    (x + across + radius, y, z + 0.12 + radius),
                    (x + across + radius, y + 0.14, z + 0.12 + radius),
                    radius * 1.35,
                    "steel",
                )
            across += radius * 2 + 0.12


def heater(x, y) -> None:
    box((x, y, 3.0), (4.0, 4.0, 4.6), "paint")
    for z in (1.4, 2.6, 3.8, 5.0):
        box((x, y, z), (4.1, 4.1, 0.16), "steel")
    rod((x, y, 5.2), (x, y, 16), 0.8, "paint")
    for z in (14.0, 15.0):
        rod((x, y, z), (x, y, z + 0.5), 0.84, "teal")
    deck(x, y, 9.5, 1.6)


def build() -> None:
    box((0, 30, -0.05), (160, 110, 0.1), "floor")
    compressor()
    column(0, 27, 2.1, 20.5, (6.5, 10.5, 14.5, 18.0))
    pipe([(0, 24.6, 1.6), (0, 20, 1.6)], 0.4, "satin")
    centre = set(bpy.data.objects)
    compressor_side()
    rack(6.2)
    column(4.4, 18, 0.95, 11.2, (5.0, 8.2))
    column(8.8, 25, 1.35, 15.5, (7.5, 11.0, 14.0))
    heater(13.6, 33)
    sphere_tank(15.5, 21, 3.6)
    pipe([(2.05, 27, 16.5), (4.6, 27, 16.5), (4.6, 27, 3)], 0.3, "satin", 0.9)
    pipe([(1.9, 26, 8.6), (4.4, 26, 8.6), (4.4, 19, 8.6)], 0.2, "teal", 0.6)
    pipe([(4.4, 18, 12.0), (4.4, 18, 12.9), (8.8, 24, 12.9), (8.8, 24, 12.0)], 0.2, "satin", 0.6)
    pipe([(4.4, 17, 2.4), (4.4, 12, 2.4), (6.2, 12, 2.4)], 0.2, "steel", 0.5)
    for y in (6, 11):  # exchangers between the racks
        rod((2.9, y, 1.3), (2.9, y + 3.6, 1.3), 0.62, "satin")
        rod((2.9, y - 0.12, 1.3), (2.9, y + 0.05, 1.3), 0.78, "steel")
        for dy in (0.7, 2.9):
            box((2.9, y + dy, 0.5), (0.9, 0.25, 1.0), "dark")
    for obj in [o for o in bpy.data.objects if o not in centre]:
        twin = obj.copy()
        twin.matrix_world = MIRROR @ obj.matrix_basis
        bpy.context.collection.objects.link(twin)


# ---------- light and camera ----------


def panel(at, towards, size, power: float, colour: str) -> None:
    lamp = bpy.data.lights.new("panel", "AREA")
    lamp.shape, lamp.size, lamp.size_y, lamp.energy = "RECTANGLE", size[0], size[1], power
    lamp.color = linear(colour)[:3]
    obj = bpy.data.objects.new("panel", lamp)
    obj.location = at
    obj.rotation_euler = (Vector(towards) - Vector(at)).to_track_quat("-Z", "Y").to_euler()
    obj.visible_camera = False
    bpy.context.collection.objects.link(obj)


def light(day: bool) -> None:
    world = bpy.data.worlds.new("sky")
    world.use_nodes = True
    sky = world.node_tree.nodes["Background"]
    sky.inputs[0].default_value = linear("#eef4fa" if day else "#27466f")
    sky.inputs[1].default_value = 0.5 if day else 0.28
    bpy.context.scene.world = world
    k = 0.5 if day else 0.62
    cool, teal = ("#ffffff", "#e3f3f8") if day else ("#cfe3ff", "#54d6e8")
    for side in (-1, 1):
        panel(
            (side * 5.0, -5.5, 5.5), (0, 0, AXIS), (1.2, 6), 520 * k, cool
        )  # strips on the machine
        panel((side * 4.2, 5.5, 5.2), (0, 1, 2.6), (1.0, 4), 420 * k, teal)  # rim from behind
        panel(
            (side * 20, 4, 24), (side * 3, 26, 9), (14, 14), (7000 if day else 17000) * k, cool
        )  # the towers
    panel((0, -2.5, 9.5), (0, 0.3, AXIS), (4.5, 2.5), 560 * k, cool)
    panel(
        (0, 46, 10), (0, 20, 8), (40, 18), (6000 if day else 9000) * k, teal
    )  # glow behind the plant


def setup_camera(pixels: int) -> None:
    scene = bpy.context.scene
    eye = bpy.data.cameras.new("eye")
    eye.sensor_width, eye.lens, eye.clip_end = 36, 41, 300
    eye.shift_y = 0.205  # look up without tilting, so uprights stay upright
    camera = bpy.data.objects.new("eye", eye)
    camera.location, camera.rotation_euler = (0, -12.2, 2.05), (math.pi / 2, 0, 0)
    scene.collection.objects.link(camera)
    scene.camera = camera
    scene.render.engine = "CYCLES"
    scene.render.resolution_x = scene.render.resolution_y = pixels
    scene.render.film_transparent = True
    scene.cycles.use_denoising = True
    scene.cycles.max_bounces = 6
    scene.render.image_settings.color_mode = "RGBA"


def shoot(path: Path, samples: int, transform: str) -> np.ndarray:
    scene = bpy.context.scene
    scene.cycles.samples = samples
    scene.view_settings.view_transform = transform
    scene.render.filepath = str(path)
    bpy.ops.render.render(write_still=True)
    return np.asarray(Image.open(path).convert("RGBA"), dtype=np.float32) / 255


def distance_material() -> bpy.types.Material:
    """Shows how far each point is from the camera: 0 at the machine, 1 at 60 m."""
    material = bpy.data.materials.new("distance")
    material.use_nodes = True
    nodes, links = material.node_tree.nodes, material.node_tree.links
    far, ramp, glow = (nodes.new(f"ShaderNode{n}") for n in ("CameraData", "MapRange", "Emission"))
    ramp.inputs["From Min"].default_value, ramp.inputs["From Max"].default_value = 15, 62
    links.new(far.outputs["View Z Depth"], ramp.inputs["Value"])
    links.new(ramp.outputs["Result"], glow.inputs["Color"])
    links.new(glow.outputs["Emission"], nodes["Material Output"].inputs["Surface"])
    return material


def finish(picture: np.ndarray, depth: np.ndarray, day: bool) -> Image.Image:
    """Haze over distance, a sky behind, and a glow around the lamps."""
    size = picture.shape[0]
    fog = np.array([int(FOG["day" if day else "night"][i : i + 2], 16) / 255 for i in (1, 3, 5)])
    down = np.linspace(0, 1, size)[:, None, None]
    across = np.linspace(-1, 1, size)[None, :, None]
    # Brightest low in the middle, behind the plant.
    near = np.exp(-((across / 0.62) ** 2) - ((down - 0.52) / 0.3) ** 2)
    light_sky = np.array([1.0, 1.0, 1.0]) if day else np.array([0.16, 0.42, 0.52])
    sky = fog * (1 - near * 0.8) + light_sky * near * 0.8
    if not day:
        sky = sky * (0.62 + 0.38 * np.clip(down * 1.8, 0, 1))
    haze = np.clip(depth[..., :1], 0, 1) ** 0.8 * (0.66 if day else 0.68)
    solid = picture[..., 3:]
    colour = picture[..., :3] * (1 - haze) + sky * haze
    colour = colour * solid + sky * (1 - solid)
    if day:  # clearer whites and deeper shade
        colour = (colour - 0.5) * 1.14 + 0.53
    bright = np.clip(picture[..., :3] - 0.82, 0, 1) * solid * (1.0 if day else 3.2)
    glow = Image.fromarray((np.clip(bright, 0, 1) * 255).astype(np.uint8))
    for radius, gain in ((0.004, 0.5), (0.016, 0.55)) if not day else ():
        soft = np.asarray(glow.filter(ImageFilter.GaussianBlur(radius * size)), np.float32) / 255
        colour = 1 - (1 - np.clip(colour, 0, 1)) * (1 - np.clip(soft * gain * 2, 0, 1))
    return Image.fromarray((np.clip(colour, 0, 1) * 255 + 0.5).astype(np.uint8))


def draw(theme: str, pixels: int, samples: int) -> None:
    day = theme == "day"
    bpy.ops.wm.read_factory_settings(use_empty=True)
    make_materials(day)
    build()
    light(day)
    setup_camera(pixels)
    with tempfile.TemporaryDirectory() as folder:
        picture = shoot(Path(folder) / "picture.png", samples, "AgX")
        bpy.context.view_layer.material_override = distance_material()
        depth = shoot(Path(folder) / "depth.png", 4, "Raw")
    OUT.mkdir(exist_ok=True)
    finish(picture, depth, day).save(OUT / f"plant-{theme}.webp", quality=84, method=6)


if __name__ == "__main__":
    wanted = [sys.argv[1]] if len(sys.argv) > 1 else ["day", "night"]
    size = int(sys.argv[2]) if len(sys.argv) > 2 else 1600
    quality = int(sys.argv[3]) if len(sys.argv) > 3 else 48
    for each in wanted:
        draw(each, size, quality)
