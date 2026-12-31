"""A tiny physical shot through Blender, the alpha codec, GPU and the layout pass."""

from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import cv2 as cv
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from studio.images import imread, imwrite
from studio import picture, project, props, safe
from studio.runtime import ff, load, run
from studio.sets import build_set
from studio.stage import Stage

RIG = """import bpy, math

def setup(scene, ctx):
    ctx["studio"]()
    bpy.ops.object.camera_add(location=(0, -6, 0), rotation=(math.pi/2, 0, 0))
    scene.camera = bpy.context.object
    bpy.ops.mesh.primitive_torus_add(major_radius=.60, minor_radius=.19,
                                   rotation=(1.10, .15, 0))
    ctx["subject"] = bpy.context.object

def frame(scene, ctx):
    ctx["subject"].location.x = ctx["u"] * .38 - .19
"""


SAMPLE = """def setup(scene, ctx):
    kit = ctx["kit"]
    kit.camera(scene, (0, -1, 8), ortho=7.2)
    ctx["studio"]()
    base = kit.surface("Enamel", (.12, .32, .47), coat=.35, grain=36)
    print_layer = kit.surface("Ink", (.5, .36, .22), metal=.2,
                              print_file=ctx["assets"]["print"])
    ctx["motions"] = []
    for i in (-1, 1):
        root = kit.group("Pivot", (0, 1.8*i, 0))
        root.rotation_euler.y = -.55
        ctx["motions"].append(kit.drive(root, turn=(0, 1.1, 0), shift=(.16*i, 0, 0),
                                        span=(.1, 1) if i == 1 else (0, .9)))
        part = kit.body("Upper" if i == 1 else "Lower", (1.85, 1.25, .26), base,
                        radius=.17, bevel=.04, parent=root)
        kit.imprint(part, print_layer, (1.85, 1.25))
        ctx["subjects"].append(part)
    ctx["margin"] = .04

def frame(scene, ctx):
    for move in ctx["motions"]:
        move(1)
        assert move(0) == 0
        move(ctx["u"])
"""


def objects(p, root, raw, fps):
    from studio.art import plates
    from studio.vector import svg
    mark = root / "mark.png"
    assert imwrite(str(mark), svg(
        '<svg viewBox="0 0 100 100"><path fill="#bdf" d="M10 80 L40 14 L90 50 Z"/></svg>',
        190, 128))
    project.add(p, "print", mark, "test", "", "test")
    (p / "scenes/product.py").write_text(SAMPLE)
    args = (p, "objects", "scene", 3, 0, "", "", 180, 3, 0, "")
    opts = dict(rig="product", alpha=True, grid=[2, 1], assets=["print"])
    build_set(*args, **opts)
    cat = load(p / "sources.json")
    item = cat["objects"]
    props.verify(item)
    assert "mesh" in item["poses"]
    # A sub-key movement must travel on actual boundaries even at fixed size and position.
    from studio.surface import shade
    first, second = item["poses"]["frames"][:2]
    images = [shade(Path(item["path"]).parent, item["poses"]["mesh"], 3, 0,
                    first["sha"], second["sha"], (0, 0, 180, 160), (180, 320), i/10)
              for i in range(11)]
    original = imread(str(props.source(item, 0)), cv.IMREAD_UNCHANGED)[:160]
    alpha = images[0][:,:,3] > 140
    truth = original[:,:,3] > 140
    assert (truth & alpha).sum() / (truth | alpha).sum() > .95
    assert np.abs(original[truth & alpha,:3].astype(float) -
                  images[0][truth & alpha,:3]).mean() < 4
    assert all(np.any(a[:,:,3] != b[:,:,3]) for a,b in zip(images, images[1:]))
    # Project a named point halfway between real poses and verify its relation
    # to the GPU silhouette. Drop a pin in the other cell, even in dry layout.
    track = []
    for i in range(11):
        pair = []
        for dry in (True, False):
            st = Stage(i / 60, dry=dry)
            st.rect(540, 960, 1080, 1920, "000000")
            props.place(st, item, 0, i / 20, x=450, y=640, w=385, rot=.26,
                        pins={"tip": ("Upper", (.7, 0, .13)), "other": ("Lower", (0, 0, 0))})
            assert "other" not in st.pins
            pair.append(st.pins["tip"])
            if not dry:
                x, y = map(round, pair[-1])
                assert st.finish()[y, x].max() > 10
        assert pair[0] == pair[1]
        track.append(pair[0])
    assert np.linalg.norm(np.subtract(track[0], track[-1])) > 5
    assert np.max(np.abs(np.diff(track, n=2, axis=0))) < .001
    print("PASS / independently timed pivots and named mesh pins across 11 projected frames")
    print("PASS / Blender to projected GPU geometry, 11 in-between silhouettes and key alignment")
    assert len(item["poses"]["frames"]) == 3 and item["derived"] == ["print"]
    build_set(*args, **opts)
    assert item == load(p / "sources.json")["objects"]
    # Three physical poses are independent of the duration of the edit.
    layer = dict(src="objects", part=0, pins={"tip": ["Upper", [.7, 0, .13]]},
                 pose=dict(x=[330, 510], y=572,
                 w=346, rot=[-.25, .25], view=[0, .5, 1], sh=.18))
    shot = dict(base="host", at=0, end=.6, layers=[layer])
    plan = dict(fps=fps, scenes=[shot], captions=[])
    picture.preflight(plan, cat)
    assert picture.layout(p, plan, cat, [])["outside"] == 0
    source = picture.Frames(cat["host"], 0, fps, frames=3)
    try:
        frames = []
        for j in range(3):
            i = (round(.6 * fps) - 1) * j // 2
            st = Stage(i / fps)
            st.guard = safe.Guard(st.t)
            host = source.read(j)
            st.p(host, dyn=True)
            picture.layers(st, shot, i, fps, host, {}, cat)
            props.place(st, item, 1, 1-j/2, x=460, y=1040, w=320, blur=.8)
            st.vector('<svg viewBox="0 0 80 80"><circle cx="40" cy="40" r="25" fill="#fc8"/></svg>',
                      x=640, y=500, w=80, h=80, core=True)
            frames.append(st.finish())
        assert np.count_nonzero(cv.absdiff(frames[0],frames[-1]) > 4) > 3000
        assert frames[0][560, 330, 1] > 20 and frames[-1][1040, 460, 1] > 20
    finally:
        source.close()
    preview = plates(p, ["host"], .05, .8, .3)["host"]
    assert imread(preview["preview"]).shape[:2] == (300, 1350)
    layer["pose"]["x"] = [350, 39, 350]
    assert picture.layout(p, plan, cat, [])["outside"] == 1
    geometry = Path(item["path"]).parent/"geometry.npz"
    geometry.write_bytes(b"broken synthetic fixture")
    try:
        props.verify(item)
    except ValueError:
        pass
    else:
        raise AssertionError("changed geometry reused")
    print("PASS / textured solids, projected meshes, three poses, plate crop, live frame + SVG + GPU")


def test(root):
    raw = root / "fixture.mov"
    run(
        *ff(
            "-f",
            "lavfi",
            "-i",
            "color=c=red:s=270x480:r=25:d=1",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=800:duration=1",
            "-c:v",
            "libx264",
            "-c:a",
            "aac",
            raw,
        )
    )
    p = project.new(root, raw)
    (p / "scenes/torus.py").write_text(RIG)
    args = (p, "test", "scene", 2, 0, "", "", 180, 2, 0, "")
    build_set(*args, rig="torus", alpha=True)
    cat = load(p / "sources.json")
    item = cat["test"]
    assert item["alpha"] and item["height"] == 320
    assert "CYCLES AgX" in (Path(item["path"]).parent / "blender.log").read_text()
    build_set(*args, rig="torus", alpha=True)
    assert load(p / "sources.json")["test"] == item
    fps = load(p / "edit.json")["fps"]
    reader = picture.Frames(item, 0, fps, width=180, height=320, frames=2)
    try:
        a, b = reader.read(0), reader.read(1)
    finally:
        reader.close()
    assert a[0, 0, 3] == 0 and a[:, :, 3].max() == 255 and (a != b).any()
    st = Stage(0)
    st.rect(540, 960, 1080, 1920, "009977")
    st.p(a, w=1080, h=1920, dyn=True)
    img = st.finish()
    assert img[0, 0, 1] > 120 and img[:, :, 2].max() > 80
    print("PASS / Cycles AgX, two distinct RGBA frames, cache hit, full-bleed GPU")
    objects(p, root, raw, fps)


if __name__ == "__main__":
    with TemporaryDirectory(prefix="TF 物件-") as d:
        test(Path(d).resolve())
