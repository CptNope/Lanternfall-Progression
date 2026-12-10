# Lanternfall Progression

How [Lanternfall](https://github.com/CptNope/Laternfall) went from art and music drawn entirely in code to a generated art pack, score and sound set, made locally in ComfyUI, with a playable copy of the game and the art editor used to clean it up.

**Site:** https://cptnope.github.io/Lanternfall-Progression/

| Page | What |
| --- | --- |
| [Art](index.html) | The title screen and seven scenes sweep from the original **vector** art to the **pixel art** and the **full-resolution** version; the party walking, monsters animating, portraits close up. |
| [Music & sound](music.html) | The original **synth** music, recorded from the game, against the **generated** score, with an A/B switch that keeps your place; sound effects and jingles side by side. |
| [Play](play/index.html) | The whole game in three looks: vector (`game.html?art=off`), pixel art (`?hd=0`) and full resolution. In the game, F8 turns the new art on and off and F9 switches pixel / full resolution. Saves are kept apart from the main game. |
| [Art editor](editor/index.html) | Clean up white edge pixels left by the background cut-out, touch up pictures and edit animation frames. On this site, fixes are kept in your browser, the Play copy uses them, and **Export edits** downloads them as a zip laid out like `play/assets`. |

## Folders

| Path | What |
| --- | --- |
| `play/game.html` | Lanternfall built with the art-pack mod (`source/artpack-mod`) |
| `play/art-index.js` | List of the pictures, animations and sounds that exist (`source/make_index.py`) |
| `play/assets/` | The art pack: pixel art (`sprites/`, `backgrounds/`, `cards/`, `tiles/`, `icons/`, `ui/`) and full resolution (`hd/`, WebP at 4×) |
| `play/audio/` | 25 music tracks (128 kbps), 7 jingles, 71 sound effects |
| `audio/` | 30-second comparison clips for the music page |
| `editor/` | The art editor (static mode) |
| `source/` | The ComfyUI batch and manifest, picks, full-resolution export, audio plan, the art-pack mod, and the local test-build server and editor |

## Working locally

`source/test-build` is the local version: `Play Lanternfall test build.bat` serves the game and `Edit Lanternfall art.bat` opens the editor, which saves fixes straight to `batch\edits` next to the generated art. To bring fixes made on this site into the project, export them from the editor and copy the `edits` folder from the zip into `batch\edits` (or over `play/assets` here).

## Made with

Pixel art and scenes: MOSS-Image with a pixel-art LoRA. Walk sheets, poses and animation frames: Qwen-Image-Edit 2511 with a 4-direction walk LoRA. Music: ACE-Step 1.5. Sound effects: Stable Audio Open Small. All run locally in ComfyUI on an 8 GB laptop GPU.
