#!/usr/bin/env python3
"""Group portrait downloads and render desktop wallpapers."""

import argparse
import hashlib
import json
import math
import re
import statistics
import sys
from contextlib import contextmanager
from dataclasses import dataclass, replace
from itertools import groupby
from pathlib import Path
from tempfile import NamedTemporaryFile
from textwrap import wrap

from PIL import Image, ImageColor, ImageDraw, ImageOps, ImageStat, UnidentifiedImageError


@dataclass(frozen=True)
class Source:
    path: Path
    ratio: float
    rotation: int = 0


def read_source(path):
    with Image.open(path) as image:
        width, height = image.size
        if image.getexif().get(274) in (5, 6, 7, 8):
            width, height = height, width
    return Source(path, width / height)


def filename_order(path):
    parts = re.split(r"([0-9]+)", path.name.casefold())
    return tuple(int(part) if index % 2 else part for index, part in enumerate(parts)), path.name


def group_sources(root, output, recursive, include_landscape):
    paths = root.rglob("*") if recursive else root.iterdir()
    sources = []
    for path in paths:
        if path.is_symlink() or not path.is_file() or path.is_relative_to(output):
            continue
        try:
            source = read_source(path)
        except UnidentifiedImageError:
            continue
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as error:
            print(f"Skipping {path}: {error}", file=sys.stderr)
            continue
        if include_landscape or source.ratio < 1:
            sources.append(source)

    groups = []
    ordered = sorted(sources, key=lambda item: (item.path.parent, filename_order(item.path)))
    for _, folder_sources in groupby(ordered, key=lambda item: item.path.parent):
        seen = set()
        group = []
        for source in folder_sources:
            hasher = hashlib.sha256()
            with source.path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    hasher.update(chunk)
            digest = hasher.digest()
            if digest in seen:
                continue
            seen.add(digest)
            group.append(source)
        groups.append(group)
    return groups


def load_manifest(manifest, root):
    document = json.loads(manifest.read_text(encoding="utf-8"))
    if not isinstance(document, dict) or document.get("version") != 1:
        raise ValueError("expected a version 1 wallpaper manifest")
    entries = document.get("groups")
    if not isinstance(entries, list):
        raise ValueError("manifest 'groups' must be a list")
    rotations = document.get("rotations", {})
    if not isinstance(rotations, dict) or any(
        type(angle) is not int or angle not in (0, 90, 180, 270)
        for angle in rotations.values()
    ):
        raise ValueError("manifest 'rotations' must map image paths to 0, 90, 180, or 270")
    used_rotations = set()
    groups = []
    for entry in entries:
        if not isinstance(entry, list) or not entry:
            raise ValueError("each manifest group must be a nonempty list of image paths")
        group = []
        for name in entry:
            if not isinstance(name, str) or Path(name).is_absolute():
                raise ValueError("manifest paths must be relative to the input folder")
            path = (root / name).resolve()
            if not path.is_relative_to(root):
                raise ValueError(f"manifest path leaves the input folder: {name}")
            if group and path.parent != group[0].path.parent:
                raise ValueError(
                    f"manifest group {len(groups) + 1} mixes folders: {name}. "
                    "Split the group by folder or run scan again."
                )
            source = read_source(path)
            if name in rotations:
                angle = rotations[name]
                ratio = 1 / source.ratio if angle in (90, 270) else source.ratio
                source = replace(source, ratio=ratio, rotation=angle)
                used_rotations.add(name)
            group.append(source)
        groups.append(group)
    if unused := rotations.keys() - used_rotations:
        raise ValueError(f"rotation paths missing from manifest groups: {', '.join(sorted(unused))}")
    return groups


def check_output(path, overwrite):
    if not overwrite and (path.exists() or path.is_symlink()):
        raise FileExistsError(f"output already exists: {path} (use --overwrite to replace it)")


@contextmanager
def open_output(path, overwrite, mode, **kwargs):
    if not overwrite:
        with path.open(mode.replace("w", "x", 1), **kwargs) as stream:
            try:
                yield stream
            except Exception:
                stream.close()
                path.unlink()
                raise
        return

    # Complete the write before replacing the existing target.
    temporary = NamedTemporaryFile(mode, dir=path.parent, delete=False, **kwargs)
    temporary_path = Path(temporary.name)
    try:
        with temporary as stream:
            yield stream
        temporary_path.replace(path)
    finally:
        temporary_path.unlink(missing_ok=True)


def save_jpeg(image, path, quality, overwrite):
    with open_output(path, overwrite, "wb") as stream:
        image.save(stream, format="JPEG", quality=quality, subsampling=0)


def contact_sheets(groups, output, overwrite):
    columns, cell_width, cell_height = 8, 156, 190
    folder_labels = [
        wrap(str(group[0].path.parent), width=100, drop_whitespace=False)
        for group in groups
    ]
    rows = [
        (number, len(group), start, group[start:start + columns])
        for number, group in enumerate(groups, 1)
        for start in range(0, len(group), columns)
    ]
    page_offsets = range(0, len(rows), 12)
    paths = [output / f"contact-sheet-{offset // 12 + 1:02d}.jpg" for offset in page_offsets]
    for path in paths:
        check_output(path, overwrite)
    for offset, path in zip(page_offsets, paths):
        page = rows[offset:offset + 12]
        height = sum(
            cell_height + (28 + 16 * len(folder_labels[number - 1]) if index == 0 or start == 0 else 0)
            for index, (number, _, start, _) in enumerate(page)
        )
        sheet = Image.new("RGB", (columns * cell_width, height), "#222222")
        draw = ImageDraw.Draw(sheet)
        top = 0
        for index, (number, count, start, sources) in enumerate(page):
            if index == 0 or start == 0:
                if index > 0:
                    draw.line((8, top + 1, sheet.width - 9, top + 1), fill="#777777", width=2)
                label = f"Group {number:03d} | {count} {'image' if count == 1 else 'images'}"
                if start:
                    label += " (continued)"
                draw.text((8, top + 7), label, fill="white")
                for line in folder_labels[number - 1]:
                    draw.text((8, top + 23), line, fill="#cccccc")
                    top += 16
                top += 28
            for column, source in enumerate(sources):
                with Image.open(source.path) as original:
                    thumb = ImageOps.exif_transpose(original)
                    thumb.thumbnail((cell_width - 12, cell_height - 22), Image.Resampling.LANCZOS)
                    left = column * cell_width + (cell_width - thumb.width) // 2
                    sheet.paste(thumb.convert("RGB"), (left, top))
                draw.text((column * cell_width + 6, top + cell_height - 18),
                          f"{start + column + 1}. {source.path.stem[:22]}", fill="white")
            top += cell_height
        save_jpeg(sheet, path, 88, overwrite)


def layout_for(count, columns, rows, tile_ratio, target_ratio):
    # For a partial batch, pick a filled rectangle closest to the target shape.
    return min(
        ((cols, count // cols) for cols in range(1, min(count, columns) + 1)
         if count % cols == 0 and count // cols <= rows),
        key=lambda grid: abs(math.log(grid[0] * tile_ratio / grid[1] / target_ratio)),
        default=None,
    )


def distribute(count, columns, rows, tile_ratio, target_ratio):
    grid = layout_for(count, columns, rows, tile_ratio, target_ratio)
    if grid is not None:
        return [grid[0]] * grid[1]
    # A prime count can require rows of different lengths (e.g. 7 + 6).
    row_count = min(
        range(math.ceil(count / columns), min(rows, count) + 1),
        key=lambda n: abs(math.log((count / n) * tile_ratio / n / target_ratio)),
    )
    width, extra = divmod(count, row_count)
    return [width + (index < extra) for index in range(row_count)]


def padding_background(size, tiles, left_edge, right_edge):
    width, height = size
    colors = []
    for is_right, edge in enumerate((left_edge, right_edge)):
        channel_totals = [0, 0, 0]
        pixels = 0
        for tile in edge:
            band = max(1, tile.width // 32)
            left = tile.width - band if is_right else 0
            strip = tile.crop((left, 0, left + band, tile.height))
            for channel, total in enumerate(ImageStat.Stat(strip).sum):
                channel_totals[channel] += total
            pixels += band * tile.height
        colors.append(tuple(round(total / pixels) for total in channel_totals))

    left = max(0, min(x for _, x, _ in tiles))
    right = min(width, max(x + tile.width for tile, x, _ in tiles))
    canvas = Image.new("RGB", size, colors[0])
    if right < width:
        canvas.paste(colors[1], (right, 0, width, height))
    # The colors meet across the mosaic footprint, visible above and below it.
    gradient = Image.linear_gradient("L").transpose(Image.Transpose.ROTATE_90)
    gradient = gradient.resize((right - left, 1), Image.Resampling.BILINEAR)
    canvas.paste(ImageOps.colorize(gradient, *colors).resize((right - left, height)), (left, 0))
    return canvas


def render(sources, row_lengths, size, tile_ratio, background, crop=False):
    width, height = size
    columns, rows = max(row_lengths), len(row_lengths)
    if crop:
        # Cap crop to 45% of an outside tile so every image stays visible.
        cover = max(width / (columns * tile_ratio), height / rows)
        cap = min(width / ((columns - 0.9) * tile_ratio), height / (rows - 0.9))
        scale = min(cover, cap)
        tile_height = max(1, math.ceil(scale))
        tile_width = max(1, math.ceil(scale * tile_ratio))
    else:
        scale = min(width / (columns * tile_ratio), height / rows)
        tile_height = max(1, math.floor(scale))
        tile_width = max(1, math.floor(scale * tile_ratio))
    tiles, left_edge, right_edge = [], [], []
    top = (height - rows * tile_height) // 2
    start = 0
    for row_length in row_lengths:
        left = (width - row_length * tile_width) // 2
        for index, source in enumerate(sources[start:start + row_length]):
            with Image.open(source.path) as original:
                image = ImageOps.exif_transpose(original).convert("RGB")
                if source.rotation:
                    image = image.rotate(-source.rotation, expand=True)
                if crop:
                    tile = ImageOps.fit(image, (tile_width, tile_height), Image.Resampling.LANCZOS)
                else:
                    tile = ImageOps.contain(image, (tile_width, tile_height), Image.Resampling.LANCZOS)
                tiles.append((tile, left + (tile_width - tile.width) // 2,
                              top + (tile_height - tile.height) // 2))
                if index == 0:
                    left_edge.append(tile)
                if index == row_length - 1:
                    right_edge.append(tile)
            left += tile_width
        start += row_length
        top += tile_height
    if background is None:
        canvas = padding_background(size, tiles, left_edge, right_edge)
    else:
        canvas = Image.new("RGB", size, background)
    for tile, x, y in tiles:
        canvas.paste(tile, (x, y))
    return canvas


def mosaic_batches(group, capacity):
    batches = [group[start:start + capacity] for start in range(0, len(group), capacity)]
    if capacity > 1 and len(batches) > 1 and len(batches[-1]) == 1:
        # A two-panel grid has no spare slot to redistribute, so reuse its
        # last image. Larger grids can move a panel without any repetition.
        shared = batches[-2][-1] if capacity == 2 else batches[-2].pop()
        batches[-1].insert(0, shared)
    return batches


def build(groups, args):
    width, height = args.size
    planned = []
    for number, group in enumerate(groups, 1):
        part = 0
        for landscape, same_orientation in groupby(group, key=lambda source: source.ratio > 1):
            series = list(same_orientation)
            columns, rows = ((args.landscape_columns, args.landscape_rows)
                             if landscape else (args.columns, args.rows))
            capacity = columns * rows
            if capacity > 1 and len(series) == 1:
                print(f"Skipping single image in group {number:03d}: {series[0].path.name}",
                      file=sys.stderr)
                continue
            tile_ratio = statistics.median(source.ratio for source in series)
            for batch in mosaic_batches(series, capacity):
                part += 1
                row_lengths = distribute(len(batch), columns, rows, tile_ratio, width / height)
                name = f"wallpaper-{number:03d}-{part:02d}-{columns}x{rows}.jpg"
                planned.append((args.output_dir / name, batch, row_lengths, tile_ratio))
    for path, *_ in planned:
        check_output(path, args.overwrite)
    for path, batch, row_lengths, tile_ratio in planned:
        wallpaper = render(batch, row_lengths, args.size, tile_ratio, args.background, args.crop)
        save_jpeg(wallpaper, path, args.quality, args.overwrite)
    return len(planned)


def positive_int(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return number


def parse_size(value):
    try:
        width, height = value.lower().split("x")
        return positive_int(width), positive_int(height)
    except (ValueError, argparse.ArgumentTypeError) as error:
        raise argparse.ArgumentTypeError("expected WIDTHxHEIGHT, e.g. 3840x2160") from error


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("scan", "build"):
        subparser = commands.add_parser(command)
        subparser.add_argument("input_dir", type=Path)
        subparser.add_argument("--output-dir", type=Path, required=True)
        subparser.add_argument("--overwrite", action="store_true",
                               help="replace existing files with matching output names")
        subparser.add_argument("--recursive", action="store_true")
        subparser.add_argument("--include-landscape", action="store_true", help="include non-portrait images")
        if command == "build":
            subparser.add_argument("--manifest", type=Path, help="use saved group membership and order")
            subparser.add_argument("--columns", type=positive_int, default=3)
            subparser.add_argument("--rows", type=positive_int, default=1)
            subparser.add_argument("--landscape-columns", type=positive_int, default=1)
            subparser.add_argument("--landscape-rows", type=positive_int, default=3)
            subparser.add_argument("--size", type=parse_size, default="3840x2160")
            subparser.add_argument("--crop", action="store_true",
                                   help="fill the canvas by cropping instead of fitting whole images")
            subparser.add_argument("--background", help="solid padding color (default: sample the mosaic edges)")
            subparser.add_argument("--quality", type=int, default=94)
    args = parser.parse_args()
    root = args.input_dir.resolve()
    args.output_dir = args.output_dir.resolve()
    if not root.is_dir():
        parser.error(f"input is not a directory: {root}")
    if root.is_relative_to(args.output_dir):
        parser.error("output directory must not be the input directory or its ancestor")
    try:
        if args.command == "build" and args.background is not None:
            args.background = ImageColor.getcolor(args.background, "RGB")
        if args.command == "build" and args.manifest:
            groups = load_manifest(args.manifest, root)
        else:
            groups = group_sources(root, args.output_dir, args.recursive, args.include_landscape)
        if not groups:
            parser.error("no matching images found")
        args.output_dir.mkdir(parents=True, exist_ok=True)
        if args.command == "scan":
            manifest = args.output_dir / "wallpaper-groups.json"
            check_output(manifest, args.overwrite)
            contact_sheets(groups, args.output_dir, args.overwrite)
            entries = [[source.path.relative_to(root).as_posix() for source in group]
                       for group in groups]
            with open_output(manifest, args.overwrite, "w", encoding="utf-8") as stream:
                json.dump({"version": 1, "groups": entries}, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
            print(f"{sum(map(len, groups))} unique images in {len(groups)} groups → {args.output_dir}")
        else:
            if not 1 <= args.quality <= 100:
                parser.error("--quality must be between 1 and 100")
            print(f"{build(groups, args)} wallpapers → {args.output_dir}")
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as error:
        parser.exit(1, f"{parser.prog}: {error}\n")


if __name__ == "__main__":
    main()
