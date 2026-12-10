Lanternfall test build (art pack)
=================================

Double-click "Play Lanternfall test build.bat". A small window opens (the test server) and the
game opens in your browser at http://localhost:8765/. Close the window to stop it.

What it is
- The current Lanternfall game with an "art pack" mod built in. Wherever a generated picture or sound
  exists it is used; everything else still uses the game's vector art and synth music.
- Pictures come straight from ..\batch\assets and audio from ..\..\audio\lanternfall\picked, so a new
  pick or a finished ComfyUI job shows up after a page reload (no rebuild needed).
- F8 in the game switches between the new art and the original vector art (and music/synth).
- F9 switches between the full-resolution art (on by default; cut from the original renders at 4x,
  in ..\batch\assets\hd, made by ..\hd_export.py) and the pixel-art version. Adding ?hd=0 starts in pixel art.
  Adding ?art=off to the address starts with it off.
- Saves made here belong to http://localhost and are separate from your itch.io / GitHub copies.
- Nothing here touches the Laternfall repo.

What's covered so far
- Heroes, named NPCs, guests and townsfolk (walk sheets; party cast / knocked out / victory poses),
  every monster (24 with 3-frame animations), battle backgrounds, the title picture, town buildings,
  world-map locations and mountains, trees, signs, chests, torches, road lamps, riddle fires, hatch,
  bell, ship, airship, cats, all furniture (long pieces as strips, the rug stretched to fit), Lanterns & Lies
  cards, card back, veil, flame badges and the card table.
- Ground: world-map grass, snow, desert, sand, ash and blight, water, bridges, tree clumps and bushes; town
  paving, stone squares, fences and flowers; floors and walls for all 8 dungeon types; shrine lanterns.
- Music for every area and battle, jingles (chest, item, level up, inn, save, lantern) and the combat /
  magic / world sound effects that share the game's names.

Not hooked up yet (still vector or synth)
- Item icons in menus, deep-sea props and lamp moths, world-map roads and shorelines, battle weapons (still
  drawn by the game over the sprites), monster cries, ambience, footsteps and card-game sounds.

Files
- lanternfall-test.html   the game (built with: python3 build.py --mod mods/artpack)
- artpack.js, mod.json    the mod's source, for reference
- serve.ps1               the local server (PowerShell; only answers this PC)

Art editor (fix white edge pixels, touch up pictures, edit animations)
- Double-click "Edit Lanternfall art.bat" (close the "Play" window first if it is open, so both use the
  same server). The editor opens at http://localhost:8765/editor.html; the game is still at /.
- Left: every picture, with a red "N white" tag where light edge pixels were found. "Most white edge
  pixels first" sorts the worst to the top. Pixel / Full res (top) switches which version you edit.
- Clean white edges: "Show them" marks the pixels pink, "Clean" fixes them (pixel art: outline colour;
  full res: see-through). Check white hair, snow and silver armour before cleaning. The fringe brush (R)
  cleans only under the brush. "Batch clean this list" finds and fixes them across a whole category with
  before/after previews you can untick.
- Tools: pencil B, eraser E, colour pick I (or Alt-click), fill G, fringe brush R, move M, pan Space.
  Ctrl+Z / Ctrl+Y undo/redo, Ctrl+S save, [ ] brush size, , . previous / next frame.
- Animations: strips (monsters, props) and walk sheets show their frames at the bottom with a live
  preview. Click a frame to edit it alone; onion skin shows the previous frame. Strips can have frames
  duplicated, added, moved and deleted. Walk sheets preview each direction's walk, attack or hurt.
  Arrow keys nudge a frame by a pixel; Mirror flips one (e.g. make "right" from "left").
- Saving writes your copy to ..\batch\edits. The game and full-res mode use it instead of the generated
  picture, and ComfyUI re-runs never overwrite it. Revert deletes your copy. If you later re-generate a
  picture, revert your old fix so the new one shows.
