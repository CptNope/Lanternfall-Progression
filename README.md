# Lanternfall Progression

How [Lanternfall](https://github.com/CptNope/Laternfall) went from art and music drawn entirely in code to a generated art pack, score and sound set, made locally in ComfyUI.

- **[Art](index.html)**: seven game scenes and the title screen sweep from the original **vector** art to the new **pixel art** and the **full-resolution** version; the party walking, monsters animating and portraits close up. One self-contained HTML file.
- **[Music & sound](music.html)**: the original **synth** music (recorded from the game) against the new **generated** score, with an A/B switch that keeps your place; two new themes; sound effects and jingles side by side.

Captured from the local art-pack test build in December 2026. The original game had no image or audio files; everything here is from its own drawing and synth code, or from the generated packs.

## Files

| Path | What |
| --- | --- |
| `index.html` | Art progression (images embedded) |
| `music.html` | Music & sound progression |
| `audio/music/*-synth.mp3`, `*-new.mp3` | First 30 s of each track, loudness-matched (−16 LUFS) |
| `audio/sfx/*-synth.mp3`, `*-new.mp3` | Sound effects and jingles, peak-matched |

## Made with

Pixel art and scenes: MOSS-Image with a pixel-art LoRA. Walk sheets, poses and animation frames: Qwen-Image-Edit 2511 with a 4-direction walk LoRA. Music: ACE-Step 1.5. Sound effects: Stable Audio Open Small. All run locally in ComfyUI on an 8 GB laptop GPU.
