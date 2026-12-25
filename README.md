![Houdini to Blender Banner](assets/houdini-to-blender-banner.jpg)

# Houdini to Blender — Two-Way Bridge (`v1.1.3`)

**Houdini to Blender** is an open-source (GPL-3.0-or-later), zero-AI, two-way localhost TCP bridge between **SideFX Houdini** (`20.5` – `22.0+`) and **Blender** (`4.2 LTS` – `5.3+`).

> **Support Development ($3+ on Gumroad):** Houdini to Blender is open-source (GPL-3.0). If it saves you time in your pipeline, please consider picking it up for **$3+ on [Gumroad](https://pkrisppy.gumroad.com/l/kklyg)** — every purchase directly helps support ongoing maintenance and new free 3D tools.

- **Blender Side (`houdini_bridge`):** Studio **Cinema Slate** floating viewport card (`gpu` + `blf`, with 1-click Classic Panel fallback) + manifest-backed GitHub Releases `updater.py`.
- **Houdini Side (`HoudiniBridge`):** Native Houdini Qt (`PySide6`) dockable Python Panel + shelf tools.

> [!NOTE]
> Looking for an in-Houdini AI assistant? Check out **[HoudiPal](https://github.com/krisppy/HoudiPal)** — our separate, standalone `PySide6` AI co-pilot for Houdini.

<p align="center">
  <img src="assets/houdini-to-blender-n-panel.png" alt="Houdini to Blender Cinema Slate N-Panel" width="340" />
  <img src="assets/houdini-to-blender-hou-panel.png" alt="Houdini Bridge Qt Panel in Houdini" width="340" />
</p>

## Key Features

- **1-Click Houdini → Blender:**
  - **OpenVDB (`.vdb` & sequences):** Imports into Blender as a native `Volume` object with automatic `Y-up → Z-up` (`+90°` X) alignment, sequence frame wiring, and an auto-wired `Principled Volume` shader (`Houdini_Pyro_Volume`) mapped to `density`, `temperature`, and `flame`.
  - **Animated `.obj` + `.pc2` Mesh Cache (Apprentice-Friendly!):** When using **Playbar Frame Range** in **Auto** mode on Houdini Apprentice, exports Frame 1 as `.obj` + binary `.pc2` point cache and attaches Blender's native `Mesh Cache` (`PC2`) modifier for smooth animated RBD/Vellum playback.
  - **Wavefront OBJ (`.obj`) & Alembic (`.abc`):** Imports SOP/simulation geometry into the `Houdini Bridge` collection with in-place reload, automatic material slot rematching, and automatic `Cd` color attribute export & `Houdini_Cd_Material` shader wiring (`Attribute ("Cd") → Principled BSDF Base Color`) across `.obj`, `.obj + .pc2`, and `.abc` (supporting Point, Vertex, and Primitive `Cd`).
- **1-Click Blender → Houdini:**
  - Exports selected Blender objects (`.abc` or `.obj`) and notifies Houdini over localhost TCP (`127.0.0.1:19898`) to create or reload `/obj/from_blender_<scene>` in-place inside `hou.undos.group()`.
- **Timeline Sync:** Optional FPS and frame range synchronization in both directions.

## Houdini License & Format Compatibility

| Houdini Edition | `.vdb` (Pyro / Volumes) | `.obj` (Static Geo) | `.abc` (RBD / Vellum / Anim) |
| --- | --- | --- | --- |
| **Houdini Indie / Core / FX** | Full | Full | Full |
| **Houdini Apprentice (Free)** | Full | Full | Restricted by SideFX |

In **Auto (Smart)** mode, the Houdini sender automatically picks `.vdb` for volume/VDB geometry, `.obj` for static meshes on Apprentice, and `.abc` on Indie/Core/FX.

## Installation

### 1. Blender Extension (`houdini-to-blender_BLENDER-addon-v1.1.3.zip`)
1. Open Blender (`4.2+`), go to **Edit → Preferences → Get Extensions** (or **Add-ons → Install from Disk**).
2. Install `houdini-to-blender_BLENDER-addon-v1.1.3.zip` and enable **Houdini to Blender**.
3. Open the 3D Viewport N-panel (`N`) → **H2B** tab (listener starts on `127.0.0.1:19897` automatically). Safe to run alongside **RG Houdini Bridge** (`Houdini` tab).

### 2. Houdini Package (`houdini-to-blender_HOUDINI-package-v1.1.0.zip`)
1. Extract `houdini-to-blender_HOUDINI-package-v1.1.0.zip` and copy `HoudiniBridge.json` + `HoudiniBridge/` into your Houdini user `packages/` directory (e.g. `Documents/houdini22.0/packages/`).
2. Restart Houdini, then open **`+` → New Pane Tab Type → Python Panel → Houdini to Blender** (or add the **Houdini to Blender** shelf).

## Ports
- **Blender Listener:** `127.0.0.1:19897`
- **Houdini Listener:** `127.0.0.1:19898`

## Community & Support

- **Questions, ideas, or showcase:** [GitHub Discussions](https://github.com/krisppy/houdini-to-blender/discussions)
- **Bug reports & feature requests:** [Open an Issue](https://github.com/krisppy/houdini-to-blender/issues/new/choose)

## License
GPL-3.0-or-later — see [LICENSE](LICENSE).
