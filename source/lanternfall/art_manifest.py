"""Write the full-game art manifest for the ComfyUI batch (sprite-tools/lanternfall_batch.py).

Reads the game's own data (content/monsters.json, party and NPC looks, battle backgrounds,
map locations) and writes one entry per asset: id, stage, kind, prompt, key colour, target
size in game pixels and the file the game will load. Run from the repo root:

    python tools/art_manifest.py > art/manifest.json
"""
import colorsys, json, os, re, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

STYLE = ("16-bit SNES-era JRPG pixel art, cheerful fantasy, bright saturated colours, clean dark purple-black "
         "1-pixel outline, soft cel shading lit from the upper left, chunky hard-edged pixels")
BG_STYLE = ("16-bit SNES-era JRPG pixel art, bright saturated colours, soft cel shading, chunky hard-edged pixels")
NEG = ("blurry, smooth gradients, photorealistic, 3D render, painterly, text, letters, numbers, watermark, signature, "
       "logo, border, frame, drop shadow, cast shadow, cropped, cut off, multiple characters, duplicate, extra limbs, "
       "extra heads, dark gritty, horror, gore")
BG_NEG = ("text, letters, numbers, watermark, signature, logo, border, frame, characters, people, creatures, monsters, "
          "animals, user interface, photorealistic, 3D render, blurry")
KEYS = {"green": ("#00FF00", "pure green #00FF00", 120), "magenta": ("#FF00FF", "magenta #FF00FF", 300),
        "cyan": ("#00FFFF", "cyan #00FFFF", 180)}

# ---------------------------------------------------------------- colours -> words
NAMED = [("black", "#141414"), ("charcoal", "#3a3a40"), ("grey", "#7a7a80"), ("silver", "#c0c0c8"),
         ("white", "#f4f4f4"), ("cream", "#efe2c4"), ("beige", "#d8c8a0"), ("tan", "#c89a6a"),
         ("brown", "#7a4b2a"), ("dark brown", "#3a2a1a"), ("red", "#c0302a"), ("crimson", "#8a1a2a"),
         ("orange", "#ff7a2a"), ("amber", "#ffb04a"), ("gold", "#e8c24a"), ("yellow", "#f0e050"),
         ("olive", "#7a8a3a"), ("lime green", "#9adf5a"), ("green", "#3a9a4a"), ("dark green", "#1f4a28"),
         ("teal", "#2a8a8a"), ("aqua", "#5af0d0"), ("cyan", "#7ad8ff"), ("sky blue", "#9ad8ff"),
         ("blue", "#2e5fb8"), ("navy", "#1a2a5a"), ("indigo", "#3a2a6a"), ("purple", "#7b3fa8"),
         ("violet", "#c070ff"), ("magenta", "#c04aa8"), ("pink", "#ff8ab0"), ("pale pink", "#ffd0f0"),
         ("lavender", "#c8c8f0"), ("ice blue", "#d8f0ff"), ("coral", "#e87a8a"), ("rust", "#a03a2a")]


def rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def word(h):
    r, g, b = rgb(h)
    best = min(NAMED, key=lambda n: sum((a - c) ** 2 * w for a, c, w in zip((r, g, b), rgb(n[1]), (3, 4, 2))))
    return best[0]


def hues(colours):
    out = []
    for h in colours:
        r, g, b = (v / 255 for v in rgb(h))
        hh, s, v = colorsys.rgb_to_hsv(r, g, b)
        if s > 0.28 and v > 0.25:
            out.append(hh * 360)
    return out


def pick_key(colours):
    """The flat background colour furthest in hue from every colour of the subject."""
    hs = hues(colours)
    if not hs:
        return "green"
    dist = lambda a, b: min(abs(a - b), 360 - abs(a - b))
    return max(("green", "magenta", "cyan"), key=lambda k: (min(dist(KEYS[k][2], x) for x in hs), k == "green"))


# ---------------------------------------------------------------- characters
DEF_SKIN, DEF_HAIR = "#f1c9a0", "#7a3e1d"
SKIN_WORDS = {"#f1c9a0": "fair", "#e2b48c": "light tan", "#c98e62": "tan", "#8d5a3a": "brown", "#f6d6b8": "pale",
              "#e8c0a0": "fair", "#e8b090": "ruddy", "#a8724a": "brown", "#c8a888": "olive", "#e0b088": "tan",
              "#d8eef2": "pale blue-white", "#c8e4ea": "pale blue-grey", "#e8c08a": "tan"}
SKIN_WORDS["#c8a888"] = "light brown"   # "olive" came out as green skin


def look_text(L, who):
    skin = L.get("skin", DEF_SKIN)
    hair = word(L.get("hair", DEF_HAIR))
    words = L.get("_words", {})   # hand-set colour words where the automatic name misleads the model
    body = words.get("body") or word(L.get("body", "#4a5aa0"))
    acc = words.get("accent") or word(L.get("accent", "#e8c24a"))
    style = L.get("style", "short")
    hair_t = {"short": f"short {hair} hair", "long": f"long {hair} hair", "spiky": f"spiky {hair} hair",
              "bun": f"{hair} hair tied in a bun", "bald": f"bald head with a little {hair} hair at the sides",
              "pony": f"{hair} hair in a ponytail"}.get(style, f"{hair} hair")
    parts = [who, f"{SKIN_WORDS.get(skin, 'fair')} skin"]
    if L.get("hood"):
        parts.append(f"{body} hood over {hair_t}")
    else:
        parts.append(hair_t)
    hat = L.get("hat")
    if hat == "witch":
        parts.append(f"tall pointed {body} witch hat")
    elif hat == "cap":
        parts.append(f"{body} cap")
    elif hat == "helm":
        parts.append("steel helmet")
    if L.get("beard"):
        parts.append(f"{hair} beard")
    parts.append(f"long {body} robe with {acc} trim" if L.get("robe") else f"{body} tunic with a {acc} belt")
    if L.get("cape"):
        parts.append(f"short {word(L['cape'])} cape")
    w = L.get("weapon")
    if w:
        parts.append({"sword": "holding a short sword", "staff": "holding a wooden staff topped with a glowing orb",
                      "mace": "holding a steel mace", "dagger": "holding a dagger"}[w])
    cols = [skin, L.get("hair", DEF_HAIR), L.get("body", "#4a5aa0"), L.get("accent", "#e8c24a")] + ([L["cape"]] if L.get("cape") else [])
    return ", ".join(parts), cols


PARTY = {
    "arin": ("young hero swordsman, the Lamplighter", {"skin": "#f1c9a0", "hair": "#7a3e1d", "style": "spiky", "body": "#2e5fb8", "accent": "#e8c24a", "cape": "#b8322e", "weapon": "sword"}),
    "lyra": ("young fire mage girl, the Flamecaller", {"skin": "#f6d6b8", "hair": "#c9472f", "style": "long", "body": "#7b3fa8", "accent": "#f0d36a", "hat": "witch", "weapon": "staff"}),
    "oswin": ("kindly old tide priest", {"skin": "#e2b48c", "hair": "#d8d8d8", "style": "bald", "body": "#e9ecf2", "accent": "#3a8fd0", "beard": True, "robe": True, "weapon": "mace"}),
    "kestrel": ("nimble rogue girl", {"skin": "#c98e62", "hair": "#1f1b2e", "style": "pony", "body": "#2f6b4a", "accent": "#c7c7c7", "hood": True, "weapon": "dagger"}),
    "selene": ("mysterious dusk mage woman", {"skin": "#f6d6b8", "hair": "#a03a2a", "style": "long", "body": "#3a2a5a", "accent": "#c04aa8", "robe": True, "weapon": "staff"}),
}
NPCS = {
    "elder": ("elderly village elder woman", {"skin": "#e8c0a0", "hair": "#e8e0d0", "style": "bun", "body": "#6a4a8a", "accent": "#e8c24a", "robe": True}),
    "mother": ("kind village mother", {"skin": "#f1c9a0", "hair": "#7a3e1d", "style": "long", "body": "#a0503a", "accent": "#ffffff", "robe": True}),
    "guard": ("town guard", {"skin": "#e2b48c", "hair": "#3a2a1a", "style": "short", "body": "#5a6a8a", "accent": "#c0c0c0", "hat": "helm"}),
    "sailor": ("weathered sailor man in a striped shirt", {"skin": "#c98e62", "hair": "#1f1b2e", "style": "short", "body": "#2a5a9a", "accent": "#ffffff", "hat": "cap"}),
    "captain": ("ship captain", {"skin": "#e2b48c", "hair": "#5a3a1a", "style": "short", "body": "#7a3a3a", "accent": "#e8c24a", "hat": "helm", "beard": True}),
    "dwarf": ("stout dwarf miner", {"skin": "#e8b090", "hair": "#c06a2a", "style": "bald", "body": "#5a4a3a", "accent": "#c0a040", "beard": True}),
    "tess": ("cheerful young woman card player", {"style": "bun", "body": "#c8603a", "accent": "#ffe9a8"}),
    "yuki": ("fur-clad trapper woman", {"style": "long", "body": "#e8e8f0", "accent": "#5a8ac0", "hat": "cap"}),
    "nyx": ("mysterious fortune-teller woman", {"skin": "#a8724a", "hair": "#1a1020", "style": "long", "body": "#4a1a5a", "accent": "#e8c24a", "robe": True, "_words": {"body": "deep plum purple"}}),
    "lark": ("grinning bookie man", {"body": "#a03a2a", "accent": "#e8c24a", "hat": "cap"}),
    "dealer": ("sharp-dressed card dealer", {"skin": "#c8a888", "hair": "#e8e8e8", "style": "short", "body": "#1a1a1a", "accent": "#c83a3a"}),
    "gambler": ("ghostly gambler man, translucent pale", {"skin": "#c8e4ea", "hair": "#e8f4ff", "style": "short", "body": "#2a5a6a", "accent": "#ffe9a8"}),
    "ysolde": ("serene drowned priestess, pale and ghostly", {"skin": "#d8eef2", "hair": "#f0f8ff", "style": "long", "body": "#1a5a6a", "accent": "#5af0d0", "robe": True}),
    "mags": ("tough market woman", {"skin": "#e0b088", "hair": "#c83a2a", "style": "spiky", "body": "#3a2a3a", "accent": "#9adf5a"}),
    "whisper": ("shady information broker", {"skin": "#c8a888", "hair": "#3a3a3a", "style": "long", "body": "#2a2a3a", "accent": "#e8c24a", "hat": "cap"}),
    "arenamaster": ("burly arena master", {"skin": "#c98e62", "hair": "#1f1b2e", "style": "short", "body": "#a03a2a", "accent": "#e8c24a", "beard": True}),
    "imara": ("regal desert queen", {"skin": "#a8724a", "hair": "#1f1b2e", "style": "long", "body": "#3a8a8a", "accent": "#e8c24a", "robe": True}),
    "cael": ("gentle monk", {"skin": "#e2b48c", "hair": "#5a4a3a", "style": "short", "body": "#5a4a5a", "accent": "#ff8a4a", "robe": True, "beard": True}),
    "priestess": ("chapel priestess", {"skin": "#f1c9a0", "hair": "#c8b8a0", "style": "bun", "body": "#e9ecf2", "accent": "#3a8fd0", "robe": True}),
    "pell": ("eager young apprentice", {"style": "spiky", "body": "#3a3a6a", "accent": "#e8d070"}),
    "heistguard": ("guild guard", {"skin": "#c98e62", "hair": "#3a2a1a", "style": "short", "body": "#5a6a8a", "accent": "#e8c24a", "hat": "cap"}),
}
# Unnamed townsfolk: the game picks one of these by each NPC's seed.
TOWNSFOLK = {
    "farmer": "farmer man in a straw hat and green overalls", "merchant": "plump merchant woman in an orange apron",
    "fisher": "weathered fisherman in a yellow raincoat", "smith": "burly blacksmith in a leather apron",
    "oldman": "old man with a white beard and a walking cane", "oldwoman": "old woman with a purple shawl",
    "boy": "cheerful village boy in a red shirt", "girl": "village girl with pigtails and a blue dress",
    "noble": "noblewoman in a teal gown", "bard": "bard with a feathered hat and a lute",
    "scholar": "scholar in round glasses and brown robes", "innkeeper": "friendly innkeeper man in a white apron",
    "miner": "miner in a hard cap with a pickaxe", "trader": "desert trader in a sand-coloured headscarf",
    "snowfolk": "villager in a thick fur-lined winter coat", "dockhand": "dockhand in a striped shirt carrying a crate",
}
# Background key per townsperson where magenta would eat purple, pink or pinkish skin in the cutout.
FOLK_KEY = {"oldwoman": "green", "fisher": "green"}


# ---------------------------------------------------------------- 2.x additions
GUESTS = {
    "wren": ("elderly star-gazing sage", {"skin": "#e8c8a8", "hair": "#c8c8d8", "style": "long", "body": "#2a3a6a", "accent": "#e8d070", "robe": True, "beard": True, "weapon": "staff"}),
    "ione": ("stern lighthouse warden woman", {"skin": "#e8c8a8", "hair": "#d8d8e0", "style": "bun", "body": "#5a3a3a", "accent": "#ff8a4a", "robe": True, "weapon": "mace"}),
}
CARD_SUBJECT = {
    "harpy": "a winged woman with long wild brown hair, a human face, large feathered wings for arms and bird talons for feet, a harpy",
    "crown": "a giant floating golden crown radiating magenta energy, with no one wearing or holding it, no people",
}
FLAME_SCENE = {"ember": "surrounded by drifting embers and warm orange firelight", "stone": "in front of rugged rocky cliffs in earthy tones",
               "tide": "amid crashing blue waves and sea spray", "dawn": "bathed in soft golden dawn light with gentle sparkles"}
FLAME_EMBLEM = {"ember": "a stylised orange flame emblem", "stone": "a stylised tan stone rune emblem",
                "tide": "a stylised cyan wave emblem", "dawn": "a stylised pale gold rising sun emblem"}
MAPFEAT = {"mountain": ("rocky grey mountain peak", [32, 40]), "mountain_snow": ("snow-capped mountain peak", [32, 40]),
           "mesa": ("red sandstone desert mesa", [32, 32]), "volcano": ("small smoking volcano with glowing lava", [32, 40])}
FURNITURE = {  # interior legend in src/interior.js
    "rug": "red woven rug with a gold border, seen from above", "counter": "wooden shop counter", "bed": "wooden bed with a white pillow and a blue blanket",
    "table": "small wooden table", "chair": "wooden chair", "barrel": "wooden barrel", "pot": "clay pot", "plant": "potted green plant",
    "crate": "wooden crate", "altar": "white stone chapel altar with a blue cloth", "pew": "wooden church pew", "bars": "iron jail bars",
    "telescope": "brass telescope on a wooden tripod", "anvil": "iron anvil", "fireplace": "stone fireplace with a crackling fire",
    "shelf": "wooden shelf with jars and books", "banner": "hanging red banner with a gold lantern emblem", "window": "small wooden-framed window with blue sky",
    "trophy_shelf": "shelf with small gold trophies", "fish_tank": "glass fish tank with little fish", "music_box": "small wooden music box",
    "cat_bed": "round cushioned cat bed",
}
STRIPS = {  # furniture that runs across several tiles: drawn as a 3-tile strip (left end, middle, right end)
    "counter": "a long straight wooden shop counter running from left to right, three times as wide as it is tall, both ends visible",
    "table": "a long straight wooden dining table running from left to right, three times as wide as it is tall, both ends visible",
    "pew": "a long straight wooden church pew bench running from left to right, three times as wide as it is tall, both ends visible",
    "bars": "a straight row of iron jail bars running from left to right, three times as wide as it is tall, both ends visible",
}
WORLD_PROPS = {  # world-map and town pieces still drawn as vectors: id -> (subject, view, size, key)
    "forest_clump": ("a small clump of three round leafy green trees close together", "FRONT_MAP", [32, 32], "magenta"),
    "pine_clump": ("a small clump of three snowy pine trees close together", "FRONT_MAP", [32, 32], "magenta"),
    "deadtree_clump": ("two bare twisted dead trees close together", "FRONT_MAP", [32, 32], "green"),
    "palm_clump": ("two small palm trees close together", "FRONT_MAP", [32, 32], "magenta"),
    "bush": ("a round leafy green bush", "FRONT_MAP", [32, 24], "magenta"),
    "bridge": ("a short wooden plank bridge running from left to right, seen from directly above", "top-down view", [32, 32], "magenta"),
    "fence": ("a short straight section of wooden picket fence running from left to right", "FRONT_TOWN", [32, 24], "magenta"),
    "flowers": ("a little patch of pink, yellow, white and purple flowers", "top-down view", [32, 32], "magenta"),
    # world-map size trees and peaks: several per square, so woods and ranges grow into their own shapes
    "tree_round_s": ("a single small round leafy green tree", "FRONT_MAP", [20, 28], "magenta"),
    "tree_pine_s": ("a single small green pine tree", "FRONT_MAP", [18, 28], "magenta"),
    "tree_pine_snow_s": ("a single small snowy pine tree", "FRONT_MAP", [18, 28], "magenta"),
    "tree_dead_s": ("a single small bare twisted dead tree", "FRONT_MAP", [18, 26], "green"),
    "palm_s": ("a single small palm tree", "FRONT_MAP", [20, 30], "magenta"),
    "peak_l": ("a single rocky grey mountain peak with a little grass at its foot", "FRONT_MAP", [32, 32], "magenta"),
    "peak_s": ("a single small rocky grey hill peak", "FRONT_MAP", [22, 20], "magenta"),
    "peak_snow_l": ("a single snow-capped grey mountain peak", "FRONT_MAP", [32, 32], "magenta"),
    "peak_snow_s": ("a single small snow-capped rocky peak", "FRONT_MAP", [22, 20], "magenta"),
    "shrine_lantern_lit": ("a stone shrine altar with a big lit lantern glowing warm orange on top", "FRONT_TOWN", [32, 40], "magenta"),
    "shrine_lantern_unlit": ("a stone shrine altar with a big unlit dark iron lantern on top", "FRONT_TOWN", [32, 40], "magenta"),
}
GROUND = {  # extra seamless ground tiles (the pilot set is TILES)
    "tile_grass_b": "lush green grass with a few tiny yellow and white flowers and small darker tufts, same green as plain grass",
    "tile_grass_c": "lush green grass with a couple of small pebbles and clover, same green as plain grass",
    "tile_forest_floor": "dark green forest floor grass with moss and a few fallen leaves",
    "tile_rock": "rough grey-brown rocky mountain ground with small stones and patches of dry grass",
    "tile_snow": "soft white snow with faint blue shadows", "tile_desert": "warm orange-yellow desert sand with tiny ripples",
    "tile_ash": "dark grey volcanic ash ground with small cinders", "tile_ashsand": "light grey ashen sand with small dark pebbles",
    "tile_blight": "dark purple corrupted ground with faint glowing violet cracks",
    "tile_cobble_grass": "pale beige cobblestone town paving", "tile_cobble_stone": "grey flagstone town paving",
    "tile_cobble_ash": "dark charcoal grey ashen flagstone paving with tiny orange ember glints in the cracks, no moss, no green", "tile_cobble_snow": "frosty pale blue-grey flagstone paving with a little snow",
    "tile_cobble_sand": "sandy yellow flagstone paving", "tile_town_stone": "plain grey stone town square ground",
}
DUNGEON = {  # theme: (floor, wall) as in DTHEME (src/art.js)
    "hollow": ("mossy brown earthen cave floor", "rough brown earth and rock cave wall"),
    "shrine": ("pale blue stone shrine floor tiles", "blue stone shrine wall bricks"),
    "mine": ("brown packed dirt mine floor with small rocks", "brown rock mine wall with wooden support beams"),
    "tomb": ("sandy golden sandstone tomb floor tiles", "golden sandstone tomb wall blocks"),
    "astral": ("deep blue starry crystal floor tiles", "dark blue crystal wall with tiny star glints"),
    "spire": ("dark violet stone tower floor tiles", "dark purple stone tower wall bricks"),
    "undercity": ("dark grey worn sewer flagstones", "grey mossy sewer wall bricks"),
    "abyss": ("charcoal black stone floor with faint ember cracks", "black volcanic stone wall with faint glowing orange ember cracks, no moss, no green"),
}
DEEP = {"kelp": ("tall swaying green kelp", [32, 48]), "coral": ("pink and orange coral cluster", [32, 32]),
        "boulder": ("mossy sea-floor boulder", [32, 28]), "shells": ("little cluster of sea shells and a starfish", [24, 16]),
        "divespot": ("ring of bubbles rising from dark water", [32, 32]), "lampmoth": ("small lantern moth with softly glowing golden wings", [16, 14])}
BUILD_KIND = {"house": "cosy cottage", "shop": "village shop with a small hanging sign showing a simple picture symbol", "inn": "two-storey village inn",
              "chapel": "small stone chapel with a bell tower", "jail": "stone jailhouse with barred windows",
              "hall": "town hall with a wide entrance", "arena": "small arena building with banners"}
BUILD_THEME = {"grass": "timber-framed cream walls", "stone": "grey stone walls", "ash": "dark ashen stone walls",
               "sand": "sand-coloured adobe walls", "snow": "timber walls with snow on the roof"}
ITEM_SUBJECT = {  # where the item's name alone misleads the model
    "tmap": "rolled-up old parchment treasure map tied with string, a red X on it, no writing",
    "fifth_flame": "a small magical golden flame floating inside a clear crystal",
    "sage_circlet": "a thin silver circlet with a small blue gem, on its own",
    "lantern_crown": "a small golden crown with tiny glowing lanterns set into it, on its own",
    "desert_veil": "a folded sand-coloured silk veil with gold trim, on its own",
    "siren_scale": "a single large shimmering teal fish scale on a cord",
    "moonfin": "a silver fish-fin shaped charm on a cord",
}
WEAPON_OF = {"arin": "sword", "lyra": "magic staff or sceptre", "oswin": "mace", "kestrel": "dagger", "selene": "magic staff or tome"}
ITEM_HINT = {"use": "potion or consumable item", "armor": "piece of armour or clothing shown on its own, laid flat, with nobody wearing it, no head, no face, no person",
             "acc": "accessory or trinket shown on its own with nobody wearing it, no person",
             "key": "special quest item", "mat": "crafting material", "fish": "fish", "weapon": "weapon"}

# ---------------------------------------------------------------- monsters
MON = {
    "slime": "cute slime blob monster with big shiny eyes and a small smile", "blueslime": "cute gel slime blob monster with big shiny eyes",
    "magmaslime": "molten magma slime blob with glowing cracks", "voidslime": "dark void slime blob speckled with tiny stars",
    "nebulaslime": "nebula slime blob swirling with stars", "abyssooze": "abyssal ooze blob with dripping tendrils and many small eyes",
    "sewerooze": "murky sewer ooze blob with floating junk",
    "bat": "cave bat with leathery wings spread, small fangs", "shadebat": "shadowy bat made of dark smoke, glowing eyes",
    "harpy": "harpy, a monster with a wild-haired woman's face and torso, large feathered wings for arms and bird talons for feet", "firebat": "fire bat with burning wings",
    "moonmoth": "giant moon moth with pale glowing wings",
    "goblin": "small goblin in a leather vest holding a crude dagger, pointy ears", "hobgoblin": "big hobgoblin brute with a spiked club",
    "bandit": "desert bandit in a headscarf with a curved scimitar", "cutpurse": "hooded thief guild cutpurse with twin knives",
    "wolf": "wild grey wolf snarling", "frostwolf": "frost wolf with icy fur and frosty breath", "chimera": "chimera with a lion head, goat horns and a snake tail",
    "sphinx": "sphinx, a winged lion with a stern face", "ashhound": "ash hound, a gaunt dog with smouldering embers in its fur",
    "nightmare": "nightmare, a shadowy black horse with a flaming mane", "nightjackal": "night jackal with glowing eyes",
    "sporecap": "walking mushroom monster with a spotted cap releasing spores", "cactoid": "angry walking cactus monster with a flower on its head",
    "kelphorror": "kelp horror, a tangle of seaweed with grasping fronds",
    "rootcrawler": "root crawler, a serpent made of gnarled tree roots", "tideserpent": "tide serpent rearing out of the water",
    "seaserpent": "dark deep-sea serpent with jagged dorsal fins, long whiskers and glowing eyes, rearing up", "leviathan": "colossal leviathan sea serpent boss with a crown of spines",
    "sandworm": "giant sandworm rearing up with a round toothy mouth, only a small mound of sand at its base, the whole body visible", "cindersnake": "cinder serpent with burning scales",
    "deepone": "deep one, a fishy humanoid with webbed claws",
    "gloomcap": "giant gloom mushroom boss with a drooping cap and glowing spores",
    "sandcrab": "sand crab with big pincers", "kingcrab": "huge king crab with a crown-like shell", "scorpion": "death scorpion with raised stinger",
    "scarab": "gilded scarab beetle", "pearlguard": "armoured crab knight holding a pearl shield", "trenchcrab": "deep trench crab with spiky shell",
    "drowned": "drowned skeleton draped in seaweed", "revenant": "dwarf revenant skeleton with an axe and helmet",
    "mummy": "bandaged mummy with glowing eyes", "courtier": "drowned skeleton courtier in tattered fine clothes",
    "gravewight": "grave wight, a gaunt undead with a rusty sword",
    "wisp": "will-o-wisp, a floating flame spirit with a little face", "wraith": "shade wraith, a hooded floating ghost with claws",
    "cinderwisp": "cinder wisp, a floating ember spirit", "lampeater": "the Lamp-Eater, a huge shadow ghost boss swallowing light with a gaping maw",
    "tidewraith": "tide wraith, a ghost made of seawater", "ghostlight": "ghostlight, a small lantern-shaped ghost",
    "frostwraith": "frost wraith, an icy hooded ghost",
    "warden": "drowned warden boss, an armoured guardian covered in barnacles with a glowing lantern",
    "abbot": "the drowned abbot boss, a robed undead priest holding a glowing censer",
    "icegolem": "hulking ice golem of crystal blocks with a glowing core", "embergolem": "ember golem of cracked dark rock with lava glowing through",
    "gildedgolem": "gilded golem of gold plates", "ashgolem": "ash colossus, a towering golem of grey stone with burning cracks",
    "hearthwarden": "hearth warden boss, a fortress-like golem with a blazing furnace chest", "coralgolem": "coral golem made of pink coral",
    "snowimp": "mischievous snow imp with icicle horns", "cometimp": "comet imp with a fiery tail", "kilnimp": "kiln imp, a little fire devil",
    "ogre": "big ogre with a wooden club", "enforcer": "guild enforcer, a hulking brute in leather armour with brass knuckles",
    "vesper": "Vesper, an elegant dark sorceress boss in flowing robes with a crescent staff",
    "tombpriest": "cursed tomb priest in golden ceremonial robes", "herald": "hollow herald, an empty robe with a golden mask",
    "echo": "Vesper's echo, a ghostly mirror image of a dark sorceress", "siren": "siren of Nerith, a sea maiden with flowing hair",
    "hollowknight": "an empty suit of dark plate armour with a faintly glowing purple visor slit and a tattered grey cloak, no face, no horns", "dreadknight": "dread knight in crimson spiked armour",
    "astralknight": "astral knight in starry blue armour", "cinderknight": "cinder knight in scorched armour with a burning sword",
    "gloamknight": "gloam knight in dusky grey armour with a pale glow", "vane": "Guildmaster Vane boss, a scheming armoured guildmaster with a golden rapier",
    "sentinel": "drowned sentinel, a barnacled knight with a trident",
    "nightgaze": "night gaze, a floating eyeball monster with small wings", "starspawn": "starspawn, a floating eye wreathed in stars",
    "crownshard": "crown shard, a floating eye set in a jagged crown crystal", "deepgazer": "deep gazer, a floating eye with tendrils",
    "voiddrake": "void drake, a dark dragon with glowing wing membranes", "wyrm": "astral wyrm boss, a huge cosmic dragon with starry wings",
    "firstking": "Ozymar the First King boss, a mummified king on a golden throne-like armour with a sceptre",
    "king": "the Hollow King boss, a towering dark king in ragged robes and a golden crown",
    "orun": "Orun the Night-Bearer boss, a giant robed figure carrying a lantern of moonlight",
    "nereus": "Nereus the Drowned King boss, a sea king with a trident and a coral crown",
    "crown": "the Hollow Crown boss, a giant floating golden crown radiating magenta energy",
    "king2": "the Hollow King Unbound boss, a monstrous shadow king splitting apart with magenta and cyan light",
    "lanternjelly": "lantern jellyfish with a glowing bell", "voidjelly": "void jellyfish with starry tentacles",
    "angler": "abyssal anglerfish with a glowing lure", "hadalangler": "hadal anglerfish with needle teeth and a pink lure",
    "tide": "the Tide That Remembers boss, a towering wave with a face made of foam and drifting memories",
}
# Extra animation frames (frame 1 is the picked sprite itself). Test set first; add more once it looks right.
ANIMS = {
    # winged: wing beats
    "bat": ("mon_bat", "bat", ["its wings raised high above its body", "its wings swept down below its body"]),
    "shadebat": ("mon_shadebat", "shadow bat", ["its wings raised high above its body", "its wings swept down below its body"]),
    "firebat": ("mon_firebat", "fire bat", ["its burning wings raised high", "its burning wings swept down"]),
    "harpy": ("mon_harpy_fix", "harpy", ["keep her standing pose and body exactly the same, only her feathered wings are raised high above her head", "keep her standing pose and body exactly the same, only her feathered wings are swept down low"], 3),
    "moonmoth": ("mon_moonmoth", "moth", ["its wings raised upward and half folded", "its wings tilted down"]),
    "nightgaze": ("mon_nightgaze", "floating eye monster", ["its little wings raised high", "its little wings lowered"]),
    "voiddrake": ("mon_voiddrake", "dragon", ["its wings raised high", "its wings lowered"]),
    "wyrm": ("mon_wyrm", "dragon", ["its wings raised high", "its wings lowered"]),
    "lampmoth": ("deep_lampmoth", "moth", ["keep its body and size exactly the same, only its glowing wings are raised", "keep its body and size exactly the same, only its glowing wings are lowered"], 3),
    # flames: flicker (the body stays exactly the same)
    "wisp_v2": ("mon_wisp", "flame spirit", ["keep its round blue body, face and little robe exactly the same, only the flame on its head flickers taller and leans left",
                                          "keep its round blue body, face and little robe exactly the same, only the flame on its head is shorter and leans right"], 3),
    "cinderwisp": ("mon_cinderwisp", "ember spirit", ["keep its body and face exactly the same, only its flames flicker taller and lean left",
                                                      "keep its body and face exactly the same, only its flames are shorter and lean right"], 3),
    "cometimp": ("mon_cometimp", "comet imp", ["keep its body exactly the same, only its fiery tail flickers longer", "keep its body exactly the same, only its fiery tail flickers shorter"]),
    "torch_v2": ("prop_torch", "wall torch", ["keep the wooden handle and iron bracket exactly the same, only the flame flickers taller and leans left",
                                           "keep the wooden handle and iron bracket exactly the same, only the flame is shorter and leans right"], 3),
    "lantern": ("prop_lantern_lit", "lantern", ["keep the lantern exactly the same, only the flame inside glows brighter and larger", "keep the lantern exactly the same, only the flame inside is dimmer and smaller"]),
    "roadlamp": ("prop_roadlamp_lit", "road lamp", ["keep the post and lamp exactly the same, only the flame inside the lamp glass is slightly bigger, no glow halo", "keep the post and lamp exactly the same, only the flame inside the lamp glass is slightly smaller"]),
    "riddlefire": ("prop_riddlefire", "fire bowl", ["keep the stone bowl exactly the same, only the blue flames flicker taller and lean left", "keep the stone bowl exactly the same, only the blue flames are shorter and lean right"]),
    # squish and pulse
    "slime": ("mon_slime", "slime", ["squashed slightly flatter and wider, still the same round blob", "bouncing up slightly taller and rounder, still the same round blob, not thin"]),
    "blueslime": ("mon_blueslime", "slime", ["squashed slightly flatter and wider, still the same round blob", "bouncing up slightly taller and rounder, still the same round blob, not thin"]),
    "magmaslime": ("mon_magmaslime", "magma slime", ["squashed slightly flatter and wider, still the same round blob", "bouncing up slightly taller and rounder, still the same round blob, not thin"]),
    "voidslime": ("mon_voidslime", "void slime", ["squashed slightly flatter and wider, still the same round blob", "bouncing up slightly taller and rounder, still the same round blob, not thin"]),
    "nebulaslime": ("mon_nebulaslime", "nebula slime", ["squashed slightly flatter and wider, still the same round blob", "bouncing up slightly taller and rounder, still the same round blob, not thin"]),
    "abyssooze": ("mon_abyssooze", "ooze", ["squashed slightly flatter and wider, still the same blob", "bouncing up slightly taller with its tendrils lifted, still the same blob"]),
    "sewerooze": ("mon_sewerooze", "ooze", ["squashed slightly flatter and wider, still the same round blob", "bouncing up slightly taller and rounder, still the same round blob, not thin"]),
    "lanternjelly": ("mon_lanternjelly", "jellyfish", ["its bell contracted smaller with tentacles trailing straight down", "its bell expanded wide with tentacles spread out"]),
    "voidjelly": ("mon_voidjelly", "jellyfish", ["its bell contracted smaller with tentacles trailing straight down", "its bell expanded wide with tentacles spread out"]),
    # bosses and the rest
    "tide": ("mon_tide", "giant wave creature", ["its wave crest risen higher and curling forward", "its wave crest sunk lower with spray falling"]),
    "lampeater": ("mon_lampeater", "shadow ghost", ["its gaping maw opened wider and its arms reaching out", "its maw closed and its arms pulled in"]),
    "kelp": ("deep_kelp", "kelp", ["swaying to the left", "swaying to the right"]),
    "airship": ("prop_airship", "airship", ["its propellers in a different spinning position", "its propellers spun further around"]),
    "cat": ("prop_cat", "cat", ["its tail curled the other way", "its eyes closed in a slow blink"]),
    "cat_walk": ("prop_cat", "cat", ["walking, its left front paw stepping forward", "walking, its right front paw stepping forward"]),
    "cat_pounce": ("prop_cat", "cat", ["crouched low, ready to pounce", "leaping forward with its claws out"]),
}
MON_FIX = {"harpy": "replace the eagle head with the head of a human woman with a fierce face, wild brown hair and no beak"}
FAM_SIZE = {  # MONSTER_SIZE from src/monsters/*.js and src/deep_art.js, [width, height] at size 1
    "crab": [72, 48], "ghost": [50, 74], "bat": [64, 60], "jelly": [60, 84], "angler": [96, 70], "tide": [220, 200],
    "king2": [200, 190], "witch": [66, 104], "warden": [92, 126], "goblin": [60, 60], "serpent": [64, 64], "plant": [58, 54],
    "king": [140, 172], "knight": [60, 92], "crown": [150, 170], "wyrm": [180, 150], "ogre": [72, 88], "beast": [84, 54],
    "golem": [72, 82], "eye": [56, 70], "gloomcap": [96, 96], "skeleton": [46, 66], "slime": [56, 42], "imp": [50, 64]}

BGS = {
    "abyss": "dark abyssal chasm of black rock with glowing magenta crystal shards and purple mist",
    "arena": "colosseum arena with a sandy floor, stone stands and colourful banners, sunny sky",
    "ash": "volcanic ash wasteland with grey ash dunes, a smoking volcano and a red-orange sky",
    "astral": "starry astral plane with floating stone platforms and a nebula sky",
    "cave": "dark cave with stalactites, damp rock floor and faint blue light",
    "deep": "underwater sea floor with kelp, coral, light rays from above and bubbles",
    "desert": "sunny desert dunes with sandstone mesas and a blue sky",
    "dusk": "grassy hills at dusk under an orange and purple sunset sky",
    "forest": "sunny forest clearing with a row of round leafy trees and a blue sky",
    "hadal": "deep ocean trench with black water, glowing bioluminescent plants and a rocky rift",
    "mine": "mine tunnel with wooden supports, rails, hanging lanterns and glowing ore veins",
    "palace": "drowned underwater palace hall with marble columns covered in coral and teal light",
    "plains": "green grassy plains with rolling hills and a blue sky with soft clouds",
    "sea": "open sea with rolling waves under a bright sky, seen from a ship deck",
    "shrine": "sunken shrine with a flooded stone floor, blue pillars and water reflections",
    "snow": "snowy tundra with snow-covered pine trees and a pale overcast sky",
    "spire": "dark tower throne hall with purple banners, tall windows and a stone floor",
    "tomb": "ancient desert tomb with carved sandstone walls, torches and piles of gold",
}

LOCS = {  # map icons: 48x48, centred on their 32x32 tile and spilling over it
    "brightwater": "tiny village of three cottages with red, blue and orange roofs", "halden": "small port town with a white lighthouse",
    "ironhold": "stone mountain fortress with towers", "frostmere": "snowy village with steep roofs", "mirage": "desert town with domed sandstone buildings and palms",
    "aerie": "cliff-top town with windmills", "lastlight": "small town on ashen rocks with a glowing beacon", "nerith": "underwater city of pink coral spires inside a glowing glass dome on the sea floor",
    "hollow": "dark cave mouth in a hillside surrounded by gnarled dead trees", "shrine": "half-sunken stone shrine in water", "mine": "mine entrance in a rocky hillside with wooden beams, rails and an ore cart",
    "spire": "tall dark stone spire tower", "observatory": "observatory with a domed telescope roof", "tomb": "sandstone pyramid tomb entrance",
    "abyss": "deep jagged black chasm in the ground glowing with magenta crystals", "embercave": "glowing volcanic cave mouth", "grotto": "sea cave grotto with shells and coral",
    "palace": "sunken palace with green domes", "hadal": "dark deep trench in the blue sea floor with glowing blue plants at its edges",
}
PROPS = {  # id: (subject, view, [w, h])
    "chest_closed": ("closed wooden treasure chest with gold bands and a gold lock", "three-quarter top-down view", [24, 20]),
    "chest_open": ("open wooden treasure chest, empty inside, gold bands", "three-quarter top-down view", [24, 22]),
    "torch": ("wall torch with a burning flame", "front view", [12, 28]),
    "lantern_lit": ("iron lantern glowing with warm orange light", "front view", [16, 24]),
    "lantern_unlit": ("unlit iron lantern, dark glass", "front view", [16, 24]),
    "roadlamp_lit": ("wooden road lamp post with a glowing lantern on top", "front view", [16, 44]),
    "roadlamp_unlit": ("wooden road lamp post with a dark unlit lantern on top", "front view", [16, 44]),
    "riddlefire": ("stone fire bowl with magic blue flames", "three-quarter view", [24, 28]),
    "hatch": ("wooden trapdoor hatch in the ground with an iron ring", "top-down view", [28, 24]),
    "bell": ("brass bell hanging from a wooden frame", "front view", [24, 30]),
    "cat": ("small orange tabby cat sitting", "side view facing right", [20, 18]),
    "ship": ("small wooden sailing ship with a white sail", "side view facing right", [64, 52]),
    "airship": ("wooden airship with a big balloon and propellers", "side view facing right", [80, 60]),
    "tree_round": ("round leafy green tree", "front view", [32, 44]),
    "tree_pine": ("tall green pine tree", "front view", [28, 48]),
    "tree_pine_snow": ("pine tree covered in snow", "front view", [28, 48]),
    "tree_dead": ("bare dead tree with twisted branches", "front view", [30, 44]),
    "palm": ("palm tree", "front view", [32, 48]),
    "cactus": ("tall desert cactus with two arms", "front view", [20, 34]),
    "sign_inn": ("small hanging inn sign with a bed symbol, no letters", "front view", [20, 16]),
    "sign_item": ("small hanging shop sign with a potion bottle symbol, no letters", "front view", [20, 16]),
    "sign_arms": ("small hanging weapon shop sign with a sword symbol, no letters", "front view", [20, 16]),
    "sign_anchor": ("small hanging harbour sign with an anchor symbol, no letters", "front view", [20, 16]),
    "sign_jail": ("small hanging sign with iron bars symbol, no letters", "front view", [20, 16]),
    "sign_arena": ("small hanging arena sign with crossed swords symbol, no letters", "front view", [20, 16]),
    "sign_hall": ("small hanging town hall sign with a house symbol, no letters", "front view", [20, 16]),
}
TILES = {  # pilot set: judged tiled 3x3 in the review sheet before any full tile run
    "tile_grass": "lush green grass with a few tiny flowers", "tile_water": "calm blue water with small white wave glints",
    "tile_sand": "pale yellow beach sand with tiny pebbles", "tile_path": "plain packed brown dirt road surface with a few small pebbles and no grass",
    "tile_dungeon_floor": "grey cobblestone dungeon floor", "tile_dungeon_wall": "dark grey stone brick dungeon wall",
}


def object_prompt(subject, view, key_phrase):
    """Props and icons: the character wording ("full figure", "head") made the model draw people."""
    return (f"{subject}, {view}, a single object on its own, {STYLE}, centred, solid flat {key_phrase} background, "
            f"no people, no characters, no figures, no faces, no ground shadow, no scenery")


PROP_NEG = ("person, people, girl, boy, woman, man, character, figure, face, chibi, " )
# The game draws buildings, furniture and map icons straight-on (front faces square to the camera, seen a little
# from above). The first round came out isometric, so the redo ("f" ids) says so plainly and forbids the angle.
FRONT_NEG = ("isometric, three-quarter view, angled view, diagonal, corner view, side wall, perspective, vanishing point, "
             "rotated, tilted, ")
FRONT_TOWN = ("straight-on front view seen from slightly above, the front wall faces the camera squarely and flat, "
              "no side walls visible, orthographic, classic SNES JRPG town map style")
FRONT_ROOM = ("seen from the front and slightly above, its front face square to the camera, flat orthographic, "
              "classic SNES JRPG house interior style, not isometric")
FRONT_MAP = ("front view seen slightly from above, facing the camera squarely, flat orthographic, classic SNES JRPG "
             "world map style, not isometric")


def sprite_prompt(subject, view, key_phrase, extra=""):
    return (f"{subject}, {view}, {STYLE}, full figure, centred, empty space above the head, bottom of the figure "
            f"touching the bottom edge, solid flat {key_phrase} background, no ground shadow, no scenery{extra}")


def main():
    mon = json.load(open(os.path.join(ROOT, "content", "monsters.json"), encoding="utf-8"))["monsters"]
    out = []
    CHIBI = "chibi proportions with a big head and small body, sprite for a classic JRPG"

    def character(cid, who, look, group):
        text, cols = look_text(look, who)
        k = pick_key(cols)
        out.append({"id": f"chr_{cid}", "stage": "heroes", "kind": "character", "group": group, "key": KEYS[k][0],
                    "prompt": sprite_prompt(f"{text}, {CHIBI}", "front view facing the camera, standing idle", KEYS[k][1]),
                    "size": [64, 96], "gen": [1024, 1024], "takes": 3, "model": "moss_pixel",
                    "file": f"sprites/chars/{cid}/portrait.png"})
        out.append({"id": f"walk_{cid}", "stage": "walk", "kind": "walk4", "ref": f"chr_{cid}", "takes": 3,
                    "size": [32, 48], "file": f"sprites/chars/{cid}/sheet.png"})
        return k

    for cid, (who, look) in PARTY.items():
        k = character(cid, who, look, "party")
        for pose, words in (("cast", "seen from the side facing left, both arms raised above the head channelling magic, a small glow between the hands"),
                            ("ko", "knocked out, lying flat on the back on the ground seen from the side, eyes closed, perfectly still"),
                            ("victory", "seen from the front, cheering in victory with one fist raised high, big smile")):
            out.append({"id": f"pose_{cid}_{pose}", "stage": "poses", "kind": "pose", "ref": f"chr_{cid}", "takes": 2,
                        "key": KEYS[k][0], "size": [46, 68] if pose != "ko" else [68, 46],
                        "prompt": (f"Edit Picture 1: show the same character in a new pose: {words}. Keep the face, hair, "
                                   f"clothes, colours, proportions, size and pixel art drawing style exactly the same. Crisp "
                                   f"pixel art, no motion blur, no speed lines. Only one character, whole body visible with "
                                   f"empty space around it, centred, on a plain flat {KEYS[k][1]} background, no shadow, no text."),
                        "file": f"sprites/chars/{cid}/{pose}.png"})
    for cid, (who, look) in NPCS.items():
        character(cid, who, look, "npc")
    for cid, who in TOWNSFOLK.items():
        fk = FOLK_KEY.get(cid, "magenta")
        out.append({"id": f"chr_folk_{cid}", "stage": "heroes", "kind": "character", "group": "townsfolk", "key": KEYS[fk][0],
                    "prompt": sprite_prompt(f"{who}, {CHIBI}", "front view facing the camera, standing idle", KEYS[fk][1]),
                    "size": [64, 96], "gen": [1024, 1024], "takes": 3, "model": "moss_pixel",
                    "file": f"sprites/chars/folk_{cid}/portrait.png"})
        out.append({"id": f"walk_folk_{cid}", "stage": "walk", "kind": "walk4", "ref": f"chr_folk_{cid}", "takes": 3,
                    "size": [32, 48], "file": f"sprites/chars/folk_{cid}/sheet.png"})

    for mid, d in mon.items():
        if not isinstance(d, dict):
            continue
        fam, boss, sz = d["fam"], bool(d.get("boss")), float(d.get("size", 1))
        w, h = [round(v * sz) for v in FAM_SIZE.get(fam, [60, 60])]
        cols = d["c"]
        colour = f"{word(cols[0])} and {word(cols[1])} colouring" + (f", glowing {word(cols[2])} accents" if len(cols) > 2 else "")
        k = pick_key(cols)
        role = "JRPG battle boss, imposing and detailed" if boss else "JRPG battle enemy"
        subj = MON.get(mid, d["name"])
        gen = [1536, 1024] if w > h * 1.25 else ([1024, 1280] if h > w * 1.35 else [1024, 1024])
        out.append({"id": f"mon_{mid}", "stage": "monsters", "kind": "monster", "boss": boss, "name": d["name"], "key": KEYS[k][0],
                    "prompt": sprite_prompt(f"{subj}, {colour}, {role}", "side view facing right", KEYS[k][1]),
                    "size": [w, h], "gen": gen, "takes": 4 if boss else 3, "model": "moss_pixel",
                    "file": f"sprites/monsters/{mid}.png"})
    # Qwen edits of a picked monster, for designs MOSS keeps drawing wrong. Each writes over the
    # monster's own file, so it runs after the monster (same stage, later in the list).
    for mid, words in MON_FIX.items():
        base = next(a for a in out if a["id"] == f"mon_{mid}")
        out.append({"id": f"mon_{mid}_fix", "stage": "monsters", "kind": "pose", "ref": f"mon_{mid}", "takes": 3,
                    "key": base["key"], "size": base["size"], "name": base["name"],
                    "prompt": (f"Edit Picture 1: {words}. Keep the wings, talons, colours, pose, size and pixel art drawing "
                               f"style exactly the same. Crisp pixel art. Only one creature, whole body visible, centred, on "
                               f"a plain flat {[v[1] for v in KEYS.values() if v[0] == base['key']][0]} background, no shadow, no text."),
                    "file": base["file"]})
    for bid, desc in BGS.items():
        out.append({"id": f"bg_{bid}", "stage": "backgrounds", "kind": "background",
                    "prompt": (f"JRPG battle background, {desc}, flat side view, open level ground in the lower third, an "
                               f"empty deserted landscape with nobody in it, {BG_STYLE}, no people, no characters, no creatures, no text"),
                    "negative": BG_NEG, "size": [640, 480], "gen": [1280, 960], "takes": 2, "model": "moss_plain",
                    "file": f"backgrounds/{bid}.png"})
    for lid, desc in LOCS.items():
        out.append({"id": f"locg_{lid}", "stage": "props", "kind": "prop", "key": "#FF00FF",
                    "prompt": object_prompt(f"{desc}, tiny world map location icon showing only the buildings standing on a little patch of flat ground, "
                                            "not a floating island, no cliffs, no rock or dirt underneath", FRONT_MAP, KEYS["magenta"][1]),
                    "negative": FRONT_NEG + PROP_NEG + NEG, "size": [48, 48], "gen": [1024, 1024], "takes": 3, "model": "moss_pixel", "file": f"sprites/map/{lid}.png"})
    for pid, (subj, view, size) in PROPS.items():
        k = "magenta" if pid.startswith(("tree", "palm", "cactus")) else "green"
        out.append({"id": f"prop_{pid}", "stage": "props", "kind": "prop", "key": KEYS[k][0],
                    "prompt": object_prompt(subj, view, KEYS[k][1]), "negative": PROP_NEG + NEG, "size": size, "gen": [1024, 1024], "takes": 2,
                    "model": "moss_pixel", "file": f"sprites/props/{pid}.png"})
    for tid, desc in TILES.items():
        out.append({"id": tid, "stage": "tiles", "kind": "tile",
                    "prompt": (f"seamless tileable texture of {desc}, viewed straight from above, fills the whole image edge "
                               f"to edge with an even pattern, {BG_STYLE}, no objects, no border"),
                    "negative": BG_NEG + ", perspective, horizon, sky, vignette", "size": [32, 32], "gen": [1024, 1024],
                    "takes": 3, "model": "moss_pixel", "file": f"tiles/{tid[5:]}.png"})

    # ---------------- guests (fight beside the party; Brann reuses the Sailor)
    for cid, (who, look) in GUESTS.items():
        k = character(cid, who, look, "guest")
    out.append({"id": "pose_wren_cast", "stage": "poses", "kind": "pose", "ref": "chr_wren", "takes": 2,
                "key": next(a for a in out if a["id"] == "chr_wren")["key"], "size": [46, 68],
                "prompt": next(a for a in out if a["id"] == "pose_lyra_cast")["prompt"].replace(KEYS[pick_key(look_text(PARTY["lyra"][1], "")[1])][1],
                          [v[1] for v in KEYS.values() if v[0] == next(a for a in out if a["id"] == "chr_wren")["key"]][0]),
                "file": "sprites/chars/wren/cast.png"})
    # ---------------- title screen
    out.append({"id": "bg_title", "stage": "backgrounds", "kind": "background",
                "prompt": ("JRPG title screen illustration: a lone lamplighter with a glowing lantern standing on a grassy hill at "
                           f"night, looking over a seaside village with warm lit windows, crescent moon and many stars, {BG_STYLE}, "
                           "wide sweeping view, a calm empty starry sky across the top, no text, no lettering, no logo, no title"),
                "negative": "text, letters, words, title, logo, lettering, writing, japanese text, numbers, watermark, signature, border, frame, user interface, photorealistic, 3D render, blurry",
                "size": [640, 480], "gen": [1280, 960], "takes": 3, "model": "moss_plain", "file": "backgrounds/title.png"})
    # ---------------- world map features, interior furniture, the deep
    for fid, (subj, size) in MAPFEAT.items():
        out.append({"id": f"mapf_{fid}", "stage": "props", "kind": "prop", "key": "#FF00FF",
                    "prompt": object_prompt(subj, FRONT_MAP, KEYS["magenta"][1]),
                    "negative": FRONT_NEG + PROP_NEG + NEG, "size": size, "gen": [1024, 1024], "takes": 3, "model": "moss_pixel",
                    "file": f"sprites/map/{fid}.png"})
    for fid, subj in FURNITURE.items():
        k = "magenta" if fid in ("plant", "pot") else "green"
        if fid in STRIPS:
            out.append({"id": f"intf_{fid}", "stage": "props", "kind": "prop", "key": KEYS[k][0],
                        "prompt": object_prompt(STRIPS[fid], FRONT_ROOM, KEYS[k][1]),
                        "negative": FRONT_NEG + PROP_NEG + NEG, "size": [96, 32], "gen": [1536, 512], "takes": 3, "model": "moss_pixel",
                        "file": f"sprites/interior/{fid}_strip.png"})
            continue
        if fid == "rug":
            out.append({"id": "intf_rug", "stage": "props", "kind": "prop", "key": KEYS[k][0],
                        "prompt": object_prompt("rectangular red woven rug with a gold border and a simple pattern, seen from directly above, lying flat, filling most of the picture",
                                                "top-down view", KEYS[k][1]),
                        "negative": PROP_NEG + NEG, "size": [96, 96], "gen": [1024, 1024], "takes": 3, "model": "moss_pixel",
                        "file": "sprites/interior/rug_9slice.png"})
            continue
        out.append({"id": f"intf_{fid}", "stage": "props", "kind": "prop", "key": KEYS[k][0],
                    "prompt": object_prompt(subj, FRONT_ROOM, KEYS[k][1]),
                    "negative": FRONT_NEG + PROP_NEG + NEG, "size": [32, 32], "gen": [1024, 1024], "takes": 3, "model": "moss_pixel",
                    "file": f"sprites/interior/{fid}.png"})
    for fid, (subj, size) in DEEP.items():
        k = "magenta" if fid in ("kelp", "boulder") else "green"
        out.append({"id": f"deep_{fid}", "stage": "props", "kind": "prop", "key": KEYS[k][0],
                    "prompt": object_prompt(subj, "three-quarter top-down view as on a JRPG sea-floor map", KEYS[k][1]),
                    "negative": PROP_NEG + NEG, "size": size, "gen": [1024, 1024], "takes": 2, "model": "moss_pixel",
                    "file": f"sprites/deep/{fid}.png"})
    out.append({"id": "tile_deep_sand", "stage": "tiles", "kind": "tile",
                "prompt": (f"seamless tileable texture of pale underwater sea-floor sand with soft ripples, viewed straight from above, "
                           f"fills the whole image edge to edge with an even pattern, {BG_STYLE}, no objects, no border"),
                "negative": BG_NEG + ", perspective, horizon, sky, vignette", "size": [32, 32], "gen": [1024, 1024],
                "takes": 3, "model": "moss_pixel", "file": "tiles/deep_sand.png"})
    # ---------------- Lanterns & Lies cards
    cards_src = open(os.path.join(ROOT, "src", "cards.js"), encoding="utf-8").read()
    for cid, v, f, kind, ref in re.findall(r"(\w+): \{ v: (\d+), f: '(\w+)', (m|h): '(\w+)' \}", cards_src):
        if kind == "h":
            subj = look_text(PARTY[ref][1], PARTY[ref][0])[0]
        else:
            d = mon[ref]
            subj = CARD_SUBJECT.get(ref) or f"{MON.get(ref, d['name'])}, {word(d['c'][0])} and {word(d['c'][1])} colouring"
        out.append({"id": f"card_{cid}", "stage": "cards", "kind": "illustration", "flame": f,
                    "prompt": (f"trading card illustration of {subj}, a dramatic heroic pose {FLAME_SCENE[f]}, {BG_STYLE}, "
                               f"the scene fills the whole image, no text, no border, no frame"),
                    "negative": "text, letters, numbers, watermark, signature, logo, border, frame, card border, user interface, photorealistic, 3D render, blurry, multiple characters",
                    "size": [136, 128], "gen": [1088, 1024], "takes": 2, "model": "moss_pixel", "file": f"cards/{cid}.png"})
    for f, emb in FLAME_EMBLEM.items():
        out.append({"id": f"card_flame_{f}", "stage": "cards", "kind": "prop", "key": "#FF00FF",
                    "prompt": object_prompt(f"{emb}, round badge icon", "front view", KEYS["magenta"][1]),
                    "negative": PROP_NEG + NEG, "size": [24, 24], "gen": [1024, 1024], "takes": 2, "model": "moss_pixel",
                    "file": f"cards/flame_{f}.png"})
    out.append({"id": "card_back", "stage": "cards", "kind": "illustration",
                "prompt": (f"ornate playing card back design, deep purple with gold filigree and a glowing golden lantern emblem "
                           f"in the centre, perfectly symmetrical, {BG_STYLE}, the design fills the whole image edge to edge, no white margin, no text"),
                "negative": "text, letters, numbers, watermark, signature, people, characters, photorealistic, 3D render, blurry",
                "size": [152, 200], "gen": [768, 1024], "takes": 3, "model": "moss_pixel", "file": "cards/back.png"})
    out.append({"id": "card_veil", "stage": "cards", "kind": "illustration",
                "prompt": (f"mysterious card face hidden by swirling dark violet mist with a faint golden glow in the middle, "
                           f"{BG_STYLE}, fills the whole image, no text"),
                "negative": "text, letters, numbers, question mark, watermark, people, characters, photorealistic, 3D render, blurry",
                "size": [152, 200], "gen": [768, 1024], "takes": 2, "model": "moss_pixel", "file": "cards/veil.png"})
    out.append({"id": "card_table", "stage": "cards", "kind": "background",
                "prompt": (f"bare empty tavern table seen from straight above, plain green felt with a wooden rim, two candles and "
                           f"a small lantern on the rim, nothing on the felt, {BG_STYLE}, no text"),
                "negative": BG_NEG + ", playing cards, cards, coins, dice, chips", "size": [640, 480], "gen": [1280, 960], "takes": 2, "model": "moss_plain", "file": "cards/table.png"})
    # ---------------- town buildings, each at its own footprint
    towns = json.load(open(os.path.join(ROOT, "content", "towns.json"), encoding="utf-8"))["towns"]
    for tid, t in towns.items():
        if not isinstance(t, dict):
            continue
        for i, b in enumerate(t.get("buildings", [])):
            w, h = b["w"], b["h"]
            dx = (b.get("doorX", b["x"] + w // 2) - b["x"]) / max(1, w - 1)
            door = "on the left" if dx < 0.34 else ("on the right" if dx > 0.66 else "in the middle")
            subj = (f"{BUILD_KIND.get(b['kind'], 'building')} with a {word(b.get('roof', '#b5533c'))} roof"
                    f"{' and a chimney' if b.get('chimney') else ''}, {BUILD_THEME.get(t.get('theme', 'grass'), 'cream walls')}, "
                    f"wooden front door {door}, {w} tiles wide and {h} tiles tall, no writing or letters anywhere")
            gw, gh = (1024, round(1024 * h / w / 16) * 16) if w >= h else (round(1024 * w / h / 16) * 16, 1024)
            out.append({"id": f"bldf_{tid}_{b.get('id', i)}", "stage": "buildings", "kind": "building", "key": "#00FF00",
                        "prompt": object_prompt(subj, FRONT_TOWN, KEYS["green"][1]),
                        "negative": FRONT_NEG + PROP_NEG + NEG, "size": [w * 32, h * 32], "gen": [gw, gh], "takes": 3, "model": "moss_pixel",
                        "file": f"sprites/buildings/{tid}/{b.get('id', i)}.png"})
    # ---------------- item icons (fish drawn bigger)
    items = json.load(open(os.path.join(ROOT, "content", "items.json"), encoding="utf-8"))["items"]
    for iid, it in items.items():
        if not isinstance(it, dict):
            continue
        kind = it.get("kind", "use")
        hint = WEAPON_OF.get((it.get("who") or [""])[0], "weapon") if kind == "weapon" else ITEM_HINT.get(kind, "item")
        fish = kind == "fish"
        named = ITEM_SUBJECT.get(iid) or ITEM_SUBJECT.get(iid.rstrip("0123456789"))
        out.append({"id": f"item_{iid}", "stage": "items", "kind": "prop", "key": "#FF00FF" if fish else "#00FF00",
                    "prompt": object_prompt(f"{named or it['name']}, a JRPG inventory icon of a {hint}", "side view facing right" if fish else "front view, slightly tilted",
                                            KEYS["magenta" if fish else "green"][1]),
                    "negative": PROP_NEG + NEG, "size": [32, 24] if fish else [24, 24], "gen": [1024, 1024], "takes": 2,
                    "model": "moss_pixel", "file": f"icons/items/{iid}.png"})
    for aid, spec in ANIMS.items():
        ref, thing, changes = spec[:3]
        base = next(a for a in out if a["id"] == ref)
        kp = [v[1] for v in KEYS.values() if v[0] == base["key"]][0]
        out.append({"id": f"anim_{aid}", "stage": "frames", "kind": "anim", "ref": ref, "key": base["key"], "size": base["size"],
                    "takes": spec[3] if len(spec) > 3 else 2, "frames": [
                        (f"Edit Picture 1: show the exact same {thing} in the next frame of a looping animation: {c}. Keep "
                         f"everything else identical: the design, colours, size, position in the picture, outline and pixel "
                         f"art style. Crisp pixel art, no motion blur. Only one {thing}, on a plain flat {kp} background, no "
                         f"shadow, no text.") for c in changes],
                    "file": os.path.dirname(base["file"]) + f"/anim/{aid}.png"})
    # ---------------- world-map / town pieces, ground and dungeon tiles
    views = {"FRONT_MAP": FRONT_MAP, "FRONT_TOWN": FRONT_TOWN}
    for pid, (subj, view, size, k) in WORLD_PROPS.items():
        out.append({"id": f"world_{pid}", "stage": "props", "kind": "prop", "key": KEYS[k][0],
                    "prompt": object_prompt(subj, views.get(view, view), KEYS[k][1]),
                    "negative": FRONT_NEG + PROP_NEG + NEG, "size": size, "gen": [1024, 1024], "takes": 3, "model": "moss_pixel",
                    "file": f"sprites/world/{pid}.png"})
    tile = lambda tid, desc, file: {"id": tid, "stage": "tiles", "kind": "tile",
                                     "prompt": (f"seamless tileable texture of {desc}, viewed straight from above, fills the whole image edge "
                                                f"to edge with an even pattern, {BG_STYLE}, no objects, no border"),
                                     "negative": BG_NEG + ", perspective, horizon, sky, vignette", "size": [32, 32], "gen": [1024, 1024],
                                     "takes": 3, "model": "moss_pixel", "file": file}
    for tid, desc in GROUND.items():
        out.append(tile(tid, desc, f"tiles/{tid[5:]}.png"))
    for th, (floor, wall) in DUNGEON.items():
        out.append(tile(f"tile_{th}_floor", floor, f"tiles/dungeon/{th}_floor.png"))
        w = tile(f"tile_{th}_wall", wall, f"tiles/dungeon/{th}_wall.png")
        w["prompt"] = w["prompt"].replace("viewed straight from above", "seen flat and straight-on from the front")
        out.append(w)
        out.append(tile(f"tile_{th}_walltop", f"dark top of a {wall.split(' wall')[0]} wall seen from above, mostly shadowed", f"tiles/dungeon/{th}_walltop.png"))
    # ---------------- third try for furniture that still came out at an angle: name the head-on shape outright
    FLAT = "seen exactly head-on from the front, perfectly symmetrical, flat front elevation, no sides or top visible, not isometric, not angled"
    HEADON = {
        "chair": "a simple wooden chair seen exactly from the front, the backrest and seat facing the camera, both front legs and the backrest perfectly symmetrical",
        "shelf": "a wooden bookshelf with three shelves of books and jars, a flat rectangular front",
        "trophy_shelf": "a wooden shelf with small gold trophies, a flat rectangular front",
        "window": "a small wooden-framed window with four panes and blue sky, a flat rectangle on a wall",
        "fireplace": "a stone fireplace with a crackling fire, a flat front with an arched opening",
        "bed": "a single wooden bed seen from the foot end and above, white pillow at the top, blue blanket, perfectly symmetrical",
        "crate": "a wooden crate, one square face towards the camera",
        "fish_tank": "a glass fish tank with little fish, a flat rectangular front",
        "music_box": "a small wooden music box, a flat rectangular front with a little crank on the side",
        "altar": "a white stone chapel altar table with a blue cloth hanging down the front",
    }
    for fid, subj in HEADON.items():
        k = "green"
        out.append({"id": f"inth_{fid}", "stage": "props", "kind": "prop", "key": KEYS[k][0],
                    "prompt": object_prompt(subj, FLAT, KEYS[k][1]), "negative": FRONT_NEG + "three-quarter, side view, depth, " + PROP_NEG + NEG,
                    "size": [32, 32], "gen": [1024, 1024], "takes": 4, "model": "moss_pixel", "file": f"sprites/interior/{fid}.png"})
    for fid, subj in STRIPS.items():
        out.append({"id": f"inth_{fid}", "stage": "props", "kind": "prop", "key": KEYS["green"][0],
                    "prompt": object_prompt(subj.replace("both ends visible", "only its long front side visible, both ends visible"), FLAT, KEYS["green"][1]),
                    "negative": FRONT_NEG + "three-quarter, side view, depth, " + PROP_NEG + NEG,
                    "size": [96, 32], "gen": [1536, 512], "takes": 4, "model": "moss_pixel", "file": f"sprites/interior/{fid}_strip.png"})
    # ---------------- the world map screen: the real layout (rendered from maps.js) repainted, before and after the isle rises
    WMAP = ("Repaint Picture 1 as a beautiful hand-painted fantasy JRPG world map in 16-bit pixel art style, seen straight from above. "
            "Keep every coastline, island, lake, mountain range, forest, snowfield, desert, dark ash land and road exactly where it is "
            "and exactly the same shape and size. Deep blue painted ocean with soft little waves, forests as tiny round trees, "
            "mountains as small grey peaks, snow white, desert sandy, ash land dark grey, roads as thin dirt paths. The map fills "
            "the whole picture edge to edge. No text, no labels, no names, no compass, no border, no frame, no markers, no people.")
    for wid in ("worldmap", "worldmap_isle"):
        out.append({"id": f"ui_{wid}", "stage": "backgrounds", "kind": "repaint", "ref_image": f"refs/{wid}_ref.png",
                    "prompt": WMAP, "size": [784, 448], "gen": [1344, 768], "takes": 3, "file": f"ui/{wid}.png"})
    for a in out:  # second tries (a new id, so the batch makes fresh takes into the same file)
        if a["id"] in ("tile_cobble_ash", "tile_abyss_wall", "tile_abyss_walltop"):
            a["id"] += "_v2"
        if a["id"].startswith("locg_"):
            a["negative"] = "floating island, cliff, rock base, dirt underside, " + a["negative"]
    json.dump({"game": "lanternfall", "negative": NEG, "assets": out}, sys.stdout, indent=1)


if __name__ == "__main__":
    main()
