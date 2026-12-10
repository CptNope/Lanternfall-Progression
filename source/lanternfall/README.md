# Lanternfall art batch

Replaces Lanternfall's vector art with sprites made on this PC's ComfyUI. Nothing goes to the
cloud; the batch runs unattended through the sprite-tools queue.

## Files

| File | What it is |
| --- | --- |
| `manifest.json` | Every asset: id, stage, prompt, background key, game size, file path. Written from the game's own data by `art_manifest.py` (copy of the repo's `tools/art_manifest.py`). |
| `lanternfall.lanternfall.json` | Batch settings: models, LoRA strength, output folder. |
| `picks.json` | Your choices, `{"asset id": take number}`. Overrides the automatic pick. Create it when you need it. |
| `../lanternfall_batch.py` | The runner. `pipeline.py` hands `*.lanternfall.json` configs to it. |
| `../Make Lanternfall art.bat` | Double-click to start a stage without Claude. |
| `batch/` | Everything it makes (below). |

## Stages

Run them in this order. Each stage after **heroes** builds on the hero you pick, so look at the
heroes review before running **walk** and **poses**.

| Stage | Assets | Takes | Images | Model | About |
| --- | --- | --- | --- | --- | --- |
| heroes | 5 party, 21 named NPCs, 16 townsfolk: front idle, cleaned to a 64x96 portrait | 3 | 126 | MOSS + pixel-art LoRA | 75 min |
| walk | a 6x4 sheet per character: down/left/right/up x (3 walk, 2 attack, 1 hurt), 32x48 frames; also writes `idle.png` | 3 | 126 | Qwen-Image-Edit 2511 + 4-walk 32x48 LoRA | 60 min |
| poses | party cast, knocked out, victory (46x68 battle size) | 2 | 30 | Qwen-Image-Edit 2511 | 15 min |
| monsters | all 94 monsters, facing right, at their `MONSTER_SIZE` | 3 (bosses 4) | 299 | MOSS + pixel-art LoRA | 3-3.5 h |
| backgrounds | 18 battle backgrounds, 640x480 | 2 | 36 | MOSS plain | 35 min |
| props | 19 map icons, chests, lamps, torches, trees, ship, airship, signs | 2 | 90 | MOSS + pixel-art LoRA | 55 min |
| tiles | pilot: grass, water, sand, path, dungeon floor and wall; the review shows each tiled 3x3 | 3 | 18 | MOSS + pixel-art LoRA | 10 min |

All 725 images take about 7-8 hours at 35-45 s each on this laptop. Good split: **heroes** one
evening, then **walk poses monsters** overnight, then **backgrounds props tiles**.

## Running it

- Double-click **Make Lanternfall art.bat**, type a stage (or several, or asset ids), Enter.
  ComfyUI must be open. You can close the window; the queue keeps going.
- Or drop a job in `queue/`:
  `{"cmd": "pipeline", "config": "lanternfall/lanternfall.lanternfall.json", "only": ["heroes"]}`
  `"limit": 10` stops after 10 new images (good for a trial).
- Stopped or crashed? Run the same stage again: finished takes are kept and skipped.

## Reviewing and choosing

`batch/review/<stage>-NN.png` shows every take: the raw image, the cleaned game sprite, its
score, and the pick framed in gold. The automatic pick avoids cut-off heads, stray pieces and
broken walk grids; lines marked `<< check` in `batch/batch.log` scored low on every take.

To choose a different take, add it to `picks.json` (e.g. `{"chr_arin": 2, "mon_sphinx": 3}`),
then run `clean` (no generating) to rebuild the assets. To get new takes of an asset, raise its
`takes` in the manifest and run its id again; existing takes are kept.

## Output

| Folder | Holds |
| --- | --- |
| `batch/raw/<id>/take-NN.png` | every generated image: the high-res sources, keep them |
| `batch/takes/<id>/` | every take cleaned, for the review |
| `batch/assets/` | the picked, game-ready files at the paths the game will load (`sprites/chars/<id>/sheet.png` + `.json`, `idle.png`, `portrait.png`, cast/ko/victory; `sprites/monsters/`, `sprites/props/`, `sprites/map/`, `backgrounds/`, `tiles/`) |
| `batch/summary.json`, `picks-auto.json`, `progress.json`, `batch.log` | scores, picks, progress |

## Still to do in the game (not part of this batch)

1. **Image loader with vector fallback**: an `ART` registry that preloads `assets/...` PNGs and
   draws them where they exist; every draw function keeps its vector code as the fallback, so
   art can switch over one asset at a time.
2. **Hook points**: `drawChar` (walk sheet frames by direction and step; battle poses; `idle`),
   `drawMonster` (sprite by monster id, keeping the flash, fade and dissolve effects),
   `drawBattleBG`, `drawLocationIcon`, chests/torches/lanterns/lamps/signs/trees, NPC looks
   (named looks map to their sprite; `npcLook(seed)` picks one of the 16 townsfolk).
3. **Weapons**: keep `drawWeapon` drawing the sword/staff/mace/dagger over the sprite, so the
   walk sheet's arm-swing attacks become weapon swings and new weapons need no art.
4. **TileCache**: it treats `drawImage` as unknown and won't cache those tiles; teach it image bounds.
5. **Offline/PWA and single-file build**: add the PNGs to `sw.js` precache and `build.py`
   (pack into a few atlases, or inline as data URLs for the one-file build).
6. **Wording**: README "every pixel generated in code" and the "0 asset files" badge, the itch
   page and the jeremyanderson.tech write-up.
7. **Tiles**: only after the pilot passes in-game. Water and roads need edge/corner pieces.

## Local test (Dec 8)

11 assets covering every stage, 30 images in 20 minutes, none failed: Arin, Kestrel and the bard
(heroes), Arin's walk sheet and knocked-out pose, Goblin, The Tide That Remembers, the tomb
background, Port Halden's map icon, a closed chest and the water tile. Results are in `batch/`
and are kept: the full run skips them.

## Known limits

- MOSS paints "magenta" anywhere from #FF00FF to pink; the batch reads the real background from
  each image's border, so this is handled.
- The 4-walk LoRA sometimes breaks the 6x4 grid (about one take in three); the grid score
  catches it.
- Single-pose edits with motion words ("lunging", "recoiling") come out blurred; the battle
  attack and hurt frames come from the walk sheet instead.
- Map icons are drawn very detailed and turn to mush at 32x32 (Port Halden in the test). Before
  the props run, either let icons spill to 48x48 over their tile or simplify the prompts.
- Tiles get a seamless blend (the image mixed with itself shifted by half); judge the 3x3 view.
- No palette lock yet: once heroes are picked, build a Lanternfall palette from them and lock
  every sprite to it for a more uniform look.

## Licences

MOSS-Image, Qwen-Image-Edit 2511 and the 4-walk 32x48 LoRA are Apache 2.0. Check the pixel-art
MOSS LoRA's Civitai page before release.
