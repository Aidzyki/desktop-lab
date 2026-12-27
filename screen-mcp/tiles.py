"""Estimate quarter turns of a fixed grid by matching its shared edges."""
from io import BytesIO

from PIL import Image, ImageChops, ImageStat

import preview
from mcp_stdio import Observation, Image as MCPImage


def edges(tile):
    # Orient every seam in reading order, inset slightly to avoid grid shadows.
    n = tile.width
    inset = 1
    return (tile.crop((0, inset, n, inset+3)),
            tile.crop((n-inset-3, 0, n-inset, n)).transpose(Image.Transpose.TRANSPOSE),
            tile.crop((0, n-inset-3, n, n-inset)),
            tile.crop((inset, 0, inset+3, n)).transpose(Image.Transpose.TRANSPOSE))


def cost(a, b):
    return sum(ImageStat.Stat(ImageChops.difference(a, b)).mean) / 3


def plan(tiles, columns):
    # A frontier holds the last orientation in each column. Everything behind
    # that frontier can be minimized independently of the remaining tiles.
    sides = [[edges(tile) for tile in rotations] for rotations in tiles]
    paths = {(): (0, ())}
    for i, current in enumerate(sides):
        col = i % columns
        left = [[cost(a[1], b[3]) for b in current] for a in sides[i-1]] if col else None
        above = [[cost(a[2], b[0]) for b in current] for a in sides[i-columns]] if i >= columns else None
        new = {}
        for frontier, (score, path) in paths.items():
            for rotation in range(4):
                value = score
                if left:
                    value += left[frontier[-1]][rotation]
                if above:
                    value += above[frontier[0]][rotation]
                key = (frontier + (rotation,))[-columns:]
                choice = value, path + (rotation,)
                if key not in new or choice < new[key]:
                    new[key] = choice
        paths = new
    return min(paths.values())


def solve(data, rect, region, rows, columns, gap):
    x, y, w, h = region
    tw, th = (w-gap*(columns-1))/columns, (h-gap*(rows-1))/rows
    if min(tw, th) < 16 or abs(tw-th) > 3:
        raise ValueError("Specify the outside edges of a grid of square tiles, excluding the border")
    with Image.open(BytesIO(data), formats=["JPEG"]) as frame:
        if frame.size != tuple(rect[2:]):
            raise RuntimeError("Image dimensions differ from monitor geometry")
        board = frame.crop(preview.box_for(rect, region)).convert("RGB")
    n = min(128, round(min(tw, th)))
    tiles, centers = [], []
    for row in range(rows):
        for col in range(columns):
            u, v = col*(tw+gap), row*(th+gap)
            centers.append([x+round(u+tw/2), y+round(v+th/2)])
            tile = board.crop((round(u), round(v), round(u+tw), round(v+th))).resize((n, n))
            tiles.append([tile, tile.transpose(Image.Transpose.ROTATE_270),
                          tile.transpose(Image.Transpose.ROTATE_180), tile.transpose(Image.Transpose.ROTATE_90)])
    score, turns = plan(tiles, columns)
    assembled = Image.new("RGB", (columns*n, rows*n))
    for i, turn in enumerate(turns):
        assembled.paste(tiles[i][turn], (i%columns*n, i//columns*n))
    out = BytesIO()
    assembled.save(out, "JPEG", quality=89)
    error = score/(2*rows*columns-rows-columns)
    info = dict(source="video", centers=centers, clockwise_turns=turns,
                mean_seam_error=round(error, 2), preview="estimated arrangement, not live")
    return Observation(info, [MCPImage(out.getvalue(), "jpeg")])
