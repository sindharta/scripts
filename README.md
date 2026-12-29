# Find Duplicate Files

This repository includes a macOS-friendly Bash script for finding duplicate files recursively and exporting the results to CSV.

## Script

`bin/find-duplicate-files.sh`

## What it does

- Scans a folder recursively
- Detects duplicate files using a staged check: file size, then `cksum`, then SHA-256
- Writes a CSV report grouped by duplicate set
- Uses the SHA-256 value as the group code shown above each duplicate set
- Adds an empty row between duplicate groups
- Sorts duplicate groups by file size in descending order
- Shows progress for each major processing step

## CSV format

Each duplicate group is written like this:

```csv
"sha256-group-code"
"/full/path/to/file1.txt","123","2026-04-05 12:00:00","2026-04-05 12:00:00"
"/full/path/to/file2.txt","123","2026-04-05 12:00:00","2026-04-05 12:00:00"
,,,
```

The file rows contain:

- `file_path`
- `file_size_bytes`
- `date_created`
- `date_modified`

## Usage

```bash
./bin/find-duplicate-files.sh "/path/to/folder"
```

This creates `found-duplicates.csv` in your current working directory.

You can also provide a custom output path:

```bash
./bin/find-duplicate-files.sh "/path/to/folder" "/path/to/report.csv"
```

To print the external commands being run:

```bash
./bin/find-duplicate-files.sh --verbose "/path/to/folder"
```

The script also prints progress to the console, including the current step. The initial file-size scan shows a live processed-file count, and later stages show percentages.

## Notes

- The first parameter is required and must be a directory.
- The second parameter is optional.
- Use `--verbose` to print the external commands executed by the script.
- For speed, SHA-256 is only computed for files that already matched on file size and `cksum`.
- Only duplicate files are included in the CSV output.
- If no duplicates are found, the CSV file is created as an empty file.
- The script is intended for macOS and uses the macOS `stat` command format.

## Wallpaper mosaics

Use Python 3.9 or later and install the wallpaper dependency.

```bash
python3 -m pip install -r requirements-wallpaper.txt
```

Point the tool at any folder of images. Preview the folder groups
before building, or run `build` directly to group and render in one step.

```bash
python3 bin/wallpaper-mosaic.py scan "$HOME/Pictures/Phone Wallpapers" \
  --output-dir "$HOME/Pictures/Wallpaper Preview"

python3 bin/wallpaper-mosaic.py build "$HOME/Pictures/Phone Wallpapers" \
  --manifest "$HOME/Pictures/Wallpaper Preview/wallpaper-groups.json" \
  --output-dir "$HOME/Pictures/Desktop Wallpapers" \
  --columns 7 --rows 2 --size 3840x2160
```

- The tool corrects EXIF rotation and includes portraits by default. Use
  `--include-landscape` to include wider or square images.
- Each folder's direct images form one group. Use `--recursive` to process
  subfolders as their own groups. Move images into separate subfolders to split
  a set. Within each folder, byte-identical files are deduplicated in natural
  filename order, so `2.jpg` comes before `10.jpg`.
- Edit or reorder the manifest's lists to override automatic grouping within a
  folder. Paths are relative to the input folder and each list must contain
  images from a single folder.
- Each batch uses up to `columns × rows` images in natural filename order by
  default. Extra images go into additional wallpapers. A partial batch adapts
  its grid to use the remaining images. Multi-panel layouts skip and report
  groups with just one image. When a group has one leftover image, the tool
  moves a panel from the preceding batch, or shares that panel between
  batches for a two-panel layout.
- The tool normalizes images to the group's median aspect ratio, then centers
  the mosaic on the desktop canvas. Overhang is cropped at the outside edges.
  When full bleed would hide too much of a border image, the tool uses padding.
- Results are JPEGs. Both `scan` and `build` accept `--overwrite` to replace
  files whose names match the current run. This replaces any edits to the scan
  manifest. Other files, including extra contact sheets from previous runs,
  stay in the output folder.

For a 16:9 desktop, try 3×1, 6×2, 7×2, or 10×3.

### Reuse the same folders for X wallpapers

Scan downloaded X post folders recursively and keep the preview, manifest,
and finished wallpapers together in `~/Downloads/Desktop Wallpapers`.

```bash
python3 bin/wallpaper-mosaic.py scan --recursive "$HOME/Downloads/X Wallpapers" \
  --output-dir "$HOME/Downloads/Desktop Wallpapers" --overwrite

python3 bin/wallpaper-mosaic.py build "$HOME/Downloads/X Wallpapers" \
  --manifest "$HOME/Downloads/Desktop Wallpapers/wallpaper-groups.json" \
  --output-dir "$HOME/Downloads/Desktop Wallpapers" --overwrite \
  --columns 7 --rows 2 --size 3840x2160
```

### Sideways source images

If the picture itself is sideways, add a `rotations` map alongside `groups`
in the scan manifest. Each key is the same relative path used in `groups`.
Angles are clockwise and applied after EXIF orientation.

```json
{
  "version": 1,
  "groups": [["first-sideways.jpg", "second-sideways.jpg"]],
  "rotations": {"first-sideways.jpg": 270, "second-sideways.jpg": 270}
}
```

Build with the edited manifest. Consecutive landscape images use a separate
grid with one column and three rows by default. Set `--landscape-columns`
and `--landscape-rows` to change it. Landscape panels fit inside the canvas
without cropping, with padding wherever the stack leaves space.
