# Even Fill CDT

Blender add-on that fills a selected n-gon with even-sized faces. The outline vertices stay in place.

Uses Blender’s built-in Constrained Delaunay triangulator. Density is relative to face size and hard-capped so a small slider value cannot freeze Blender.

## Install

1. Download `even_fill_cdt.zip` from [Releases](https://github.com/E-byss/even-fill-cdt/releases), or zip this folder (`__init__.py` + `blender_manifest.toml`).
2. Blender: **Edit → Preferences → Get Extensions → Install from Disk**.
3. Enable **Even Fill CDT**.

Requires Blender 4.2 or newer (tested on 5.2).

## Use

1. Edit Mode, Face select.
2. Select a filled n-gon (4+ vertices). Triangles are skipped.
3. Sidebar **N → Edit → Even Fill**.
4. Set **Divisions** (default 10, max 24) with the − / + buttons or by typing, then **Topology**.
5. **Even Fill**.

| Topology | Result |
|----------|--------|
| Triangles | Triangle fill |
| Quads | Interior triangles are joined into quads. The rim may stay triangles |

Undo with Ctrl+Z. After running, F9 can change Divisions / Topology.

## License

GPL-3.0-or-later.
