"""Comprehensive Minecraft Taxonomy: identifies Mobs, Entities, Structures, Biomes, Tools, Items & Dimensions across script words and images."""
from __future__ import annotations

import re
from typing import Any

# Tuple: (canonical_id, mc_category, asset_role, web_search_query, aliases)
_RAW_TAXONOMY: list[tuple[str, str, str, str, list[str]]] = [
    # --- Iconic Branding ---
    ("minecraft_logo", "item", "minecraft_entity", "Minecraft official game logo", ["minecraft logo", "mc logo", "mojang logo", "mojang"]),
    ("herobrine", "mob", "minecraft_entity", "Minecraft Herobrine glowing white eyes", ["herobrine", "hero brine"]),
    ("steve", "mob", "minecraft_entity", "Minecraft Steve official render", ["steve"]),
    ("alex", "mob", "minecraft_entity", "Minecraft Alex official render", ["alex"]),

    # --- Hostile, Neutral & Passive Mobs / Entities ---
    ("ghast", "mob", "minecraft_entity", "Minecraft Ghast flying crying face", ["ghast", "ghasts", "happy ghast"]),
    ("enderman", "mob", "minecraft_entity", "Minecraft Enderman glowing purple eyes", ["enderman", "endermen"]),
    ("ender_dragon", "mob", "minecraft_entity", "Minecraft Ender Dragon boss", ["ender dragon", "enderdragon", "dragon"]),
    ("wither_skeleton", "mob", "minecraft_entity", "Minecraft Wither Skeleton nether", ["wither skeleton", "wither skeletons"]),
    ("wither", "mob", "minecraft_entity", "Minecraft Wither boss three heads", ["wither boss", "wither"]),
    ("warden", "mob", "minecraft_entity", "Minecraft Warden deep dark sculk", ["warden", "wardens"]),
    ("creeper", "mob", "minecraft_entity", "Minecraft Creeper green mob", ["creeper", "creepers", "charged creeper"]),
    ("zombie_villager", "mob", "minecraft_entity", "Minecraft Zombie Villager mob", ["zombie villager", "zombie villagers"]),
    ("zombie", "mob", "minecraft_entity", "Minecraft Zombie green mob", ["zombie", "zombies", "husk"]),
    ("skeleton", "mob", "minecraft_entity", "Minecraft Skeleton bow mob", ["skeleton", "skeletons", "stray", "bogged"]),
    ("blaze", "mob", "minecraft_entity", "Minecraft Blaze nether fortress fire mob", ["blaze", "blazes"]),
    ("breeze", "mob", "minecraft_entity", "Minecraft Breeze trial chamber mob", ["breeze"]),
    ("villager", "mob", "minecraft_entity", "Minecraft Villager emerald trade", ["villager", "villagers"]),
    ("wandering_trader", "mob", "minecraft_entity", "Minecraft Wandering Trader llama", ["wandering trader"]),
    ("pillager", "mob", "minecraft_entity", "Minecraft Pillager crossbow raid", ["pillager", "pillagers", "illager", "raiders"]),
    ("evoker", "mob", "minecraft_entity", "Minecraft Evoker vex totem magic", ["evoker", "evokers", "vex"]),
    ("vindicator", "mob", "minecraft_entity", "Minecraft Vindicator iron axe johnny", ["vindicator", "vindicators"]),
    ("ravager", "mob", "minecraft_entity", "Minecraft Ravager beast raid", ["ravager", "ravagers"]),
    ("witch", "mob", "minecraft_entity", "Minecraft Witch potion swamp", ["witch", "witches"]),
    ("iron_golem", "mob", "minecraft_entity", "Minecraft Iron Golem villager protector", ["iron golem", "iron golems", "golem"]),
    ("snow_golem", "mob", "minecraft_entity", "Minecraft Snow Golem pumpkin", ["snow golem", "snowman"]),
    ("zombified_piglin", "mob", "minecraft_entity", "Minecraft Zombified Piglin zombie pigman", ["zombified piglin", "zombie pigman", "pigman"]),
    ("piglin", "mob", "minecraft_entity", "Minecraft Piglin brute gold nether", ["piglin", "piglins", "piglin brute"]),
    ("hoglin", "mob", "minecraft_entity", "Minecraft Hoglin zoglin nether", ["hoglin", "zoglin"]),
    ("strider", "mob", "minecraft_entity", "Minecraft Strider lava nether mob", ["strider", "striders"]),
    ("magma_cube", "mob", "minecraft_entity", "Minecraft Magma Cube nether", ["magma cube"]),
    ("slime", "mob", "minecraft_entity", "Minecraft Slime green block mob", ["slime", "slimes"]),
    ("phantom", "mob", "minecraft_entity", "Minecraft Phantom night sky mob", ["phantom", "phantoms"]),
    ("drowned", "mob", "minecraft_entity", "Minecraft Drowned trident underwater mob", ["drowned"]),
    ("elder_guardian", "mob", "minecraft_entity", "Minecraft Elder Guardian ocean monument", ["elder guardian"]),
    ("guardian", "mob", "minecraft_entity", "Minecraft Guardian ocean laser", ["guardian", "guardians"]),
    ("shulker", "mob", "minecraft_entity", "Minecraft Shulker end city purple box", ["shulker", "shulkers", "shulker box"]),
    ("silverfish", "mob", "minecraft_entity", "Minecraft Silverfish stronghold stone", ["silverfish", "endermite"]),
    ("cave_spider", "mob", "minecraft_entity", "Minecraft Cave Spider mineshaft cobweb", ["cave spider", "cave spiders"]),
    ("spider", "mob", "minecraft_entity", "Minecraft Spider red eyes mob", ["spider", "spiders"]),
    ("creaking", "mob", "minecraft_entity", "Minecraft Creaking pale garden mob", ["creaking"]),
    ("allay", "mob", "minecraft_entity", "Minecraft Allay blue spirit mob", ["allay"]),
    ("axolotl", "mob", "minecraft_entity", "Minecraft Axolotl pink underwater mob", ["axolotl"]),
    ("sniffer", "mob", "minecraft_entity", "Minecraft Sniffer ancient mob", ["sniffer"]),
    ("wolf", "mob", "minecraft_entity", "Minecraft Wolf tamed dog", ["wolf", "wolves", "dog"]),
    ("cat", "mob", "minecraft_entity", "Minecraft Cat black witch creeper", ["cat", "ocelot"]),
    ("bee", "mob", "minecraft_entity", "Minecraft Bee honeycomb", ["bee", "bees"]),
    ("fox", "mob", "minecraft_entity", "Minecraft Fox snow taiga", ["fox"]),
    ("panda", "mob", "minecraft_entity", "Minecraft Panda bamboo", ["panda"]),
    ("pig", "mob", "minecraft_entity", "Minecraft Pig pink mob", ["pig", "pigs"]),
    ("sheep", "mob", "minecraft_entity", "Minecraft Sheep wool mob", ["sheep", "pink sheep"]),
    ("cow", "mob", "minecraft_entity", "Minecraft Cow mooshroom mob", ["cow", "mooshroom"]),
    ("chicken", "mob", "minecraft_entity", "Minecraft Chicken egg mob", ["chicken"]),
    ("horse", "mob", "minecraft_entity", "Minecraft Horse skeleton horse", ["horse", "skeleton horse", "zombie horse"]),
    ("frog", "mob", "minecraft_entity", "Minecraft Frog swamp mob", ["frog", "tadpole"]),
    ("camel", "mob", "minecraft_entity", "Minecraft Camel desert mob", ["camel"]),
    ("armadillo", "mob", "minecraft_entity", "Minecraft Armadillo savanna mob", ["armadillo"]),
    ("dolphin", "mob", "minecraft_entity", "Minecraft Dolphin ocean mob", ["dolphin"]),
    ("squid", "mob", "minecraft_entity", "Minecraft Glow Squid ocean", ["glow squid", "squid"]),
    ("bat", "mob", "minecraft_entity", "Minecraft Bat cave dark", ["bat"]),

    # --- Structures ---
    ("mineshaft", "structure", "minecraft_scene", "Minecraft Abandoned Mineshaft wooden rails cobwebs", ["abandoned mineshaft", "mineshaft", "mineshafts", "badlands mineshaft"]),
    ("ancient_city", "structure", "minecraft_scene", "Minecraft Ancient City deep dark portal", ["ancient city", "ancient cities", "ancient builders"]),
    ("stronghold", "structure", "minecraft_scene", "Minecraft Stronghold library end portal room", ["stronghold", "strongholds"]),
    ("nether_fortress", "structure", "minecraft_scene", "Minecraft Nether Fortress brick bridge", ["nether fortress", "fortress"]),
    ("bastion_remnant", "structure", "minecraft_scene", "Minecraft Bastion Remnant piglin blackstone", ["bastion remnant", "bastion", "treasure bastion"]),
    ("end_city", "structure", "minecraft_scene", "Minecraft End City purpur ship elytra", ["end city", "end ship", "end cities"]),
    ("woodland_mansion", "structure", "minecraft_scene", "Minecraft Woodland Mansion dark oak", ["woodland mansion", "mansion"]),
    ("ocean_monument", "structure", "minecraft_scene", "Minecraft Ocean Monument prismarine underwater", ["ocean monument", "monument", "ocean ruins"]),
    ("trial_chamber", "structure", "minecraft_scene", "Minecraft Trial Chamber copper tuff", ["trial chamber", "trial chambers", "trial spawner"]),
    ("desert_temple", "structure", "minecraft_scene", "Minecraft Desert Pyramid Temple sandstone", ["desert temple", "desert pyramid", "pyramid"]),
    ("jungle_temple", "structure", "minecraft_scene", "Minecraft Jungle Temple mossy cobblestone", ["jungle temple"]),
    ("pillager_outpost", "structure", "minecraft_scene", "Minecraft Pillager Outpost watchtower", ["pillager outpost", "outpost"]),
    ("ruined_portal", "structure", "minecraft_scene", "Minecraft Ruined Portal crying obsidian", ["ruined portal"]),
    ("village", "structure", "minecraft_scene", "Minecraft Plains Village houses", ["village", "villages", "abandoned village", "zombie village"]),
    ("igloo", "structure", "minecraft_scene", "Minecraft Igloo secret basement snow", ["igloo"]),
    ("shipwreck", "structure", "minecraft_scene", "Minecraft Shipwreck underwater chest", ["shipwreck", "buried treasure"]),
    ("dungeon", "structure", "minecraft_scene", "Minecraft Monster Room Dungeon spawner", ["monster spawner", "mob spawner", "spawner", "dungeon"]),
    ("nether_portal", "structure", "minecraft_scene", "Minecraft Nether Portal purple obsidian", ["nether portal", "obsidian portal"]),
    ("end_portal", "structure", "minecraft_scene", "Minecraft End Portal frame eye of ender", ["end portal"]),

    # --- Biomes & Dimensions ---
    ("deep_dark", "biome", "minecraft_scene", "Minecraft Deep Dark sculk cave biome", ["deep dark", "sculk cave"]),
    ("mushroom_island", "biome", "minecraft_scene", "Minecraft Mushroom Fields Island mycelium", ["mushroom island", "mushroom fields", "mushroom biome"]),
    ("crimson_forest", "biome", "minecraft_scene", "Minecraft Crimson Forest nether biome", ["crimson forest"]),
    ("warped_forest", "biome", "minecraft_scene", "Minecraft Warped Forest enderman nether", ["warped forest"]),
    ("soul_sand_valley", "biome", "minecraft_scene", "Minecraft Soul Sand Valley nether fossils", ["soul sand valley"]),
    ("basalt_deltas", "biome", "minecraft_scene", "Minecraft Basalt Deltas nether ash", ["basalt deltas"]),
    ("pale_garden", "biome", "minecraft_scene", "Minecraft Pale Garden biome fog creaking", ["pale garden"]),
    ("cherry_grove", "biome", "minecraft_scene", "Minecraft Cherry Grove pink blossom biome", ["cherry grove", "cherry blossom"]),
    ("lush_caves", "biome", "minecraft_scene", "Minecraft Lush Caves glow berries azalea", ["lush caves", "lush cave"]),
    ("dripstone_caves", "biome", "minecraft_scene", "Minecraft Dripstone Caves pointed stalactite", ["dripstone", "dripstone caves"]),
    ("amethyst_geode", "biome", "minecraft_scene", "Minecraft Amethyst Geode purple crystals", ["amethyst geode", "amethyst"]),
    ("ice_spikes", "biome", "minecraft_scene", "Minecraft Ice Spikes frozen biome", ["ice spikes"]),
    ("badlands", "biome", "minecraft_scene", "Minecraft Badlands Mesa terracotta biome", ["badlands", "mesa"]),
    ("swamp", "biome", "minecraft_scene", "Minecraft Swamp Mangrove biome", ["swamp", "mangrove"]),
    ("desert", "biome", "minecraft_scene", "Minecraft Desert sand cactus biome", ["desert"]),
    ("jungle", "biome", "minecraft_scene", "Minecraft Jungle trees bamboo biome", ["jungle"]),
    ("taiga", "biome", "minecraft_scene", "Minecraft Taiga spruce forest biome", ["taiga"]),
    ("ocean", "biome", "minecraft_scene", "Minecraft Deep Ocean underwater biome", ["ocean", "deep ocean", "underwater"]),
    ("nether", "dimension", "minecraft_scene", "Minecraft Nether dimension lava netherrack", ["the nether", "nether"]),
    ("the_end", "dimension", "minecraft_scene", "Minecraft The End dimension obsidian pillars", ["the end", "end dimension"]),
    ("far_lands", "dimension", "minecraft_scene", "Minecraft Far Lands broken terrain", ["far lands", "farlands"]),

    # --- Tools, Weapons & Armor ---
    ("netherite_sword", "tool", "minecraft_entity", "Minecraft Netherite Sword item", ["netherite sword"]),
    ("diamond_sword", "tool", "minecraft_entity", "Minecraft Diamond Sword weapon", ["diamond sword", "sword", "enchanted sword"]),
    ("netherite_pickaxe", "tool", "minecraft_entity", "Minecraft Netherite Pickaxe tool", ["netherite pickaxe"]),
    ("diamond_pickaxe", "tool", "minecraft_entity", "Minecraft Diamond Pickaxe tool", ["diamond pickaxe", "pickaxe", "pick"]),
    ("mace", "tool", "minecraft_entity", "Minecraft Mace heavy core weapon", ["mace"]),
    ("trident", "tool", "minecraft_entity", "Minecraft Trident weapon lightning", ["trident"]),
    ("elytra", "tool", "minecraft_entity", "Minecraft Elytra wings flying item", ["elytra", "wings"]),
    ("totem_of_undying", "tool", "minecraft_entity", "Minecraft Totem of Undying item", ["totem of undying", "totem"]),
    ("shield", "tool", "minecraft_entity", "Minecraft Shield blocking item", ["shield"]),
    ("crossbow", "tool", "minecraft_entity", "Minecraft Crossbow loaded weapon", ["crossbow"]),
    ("bow", "tool", "minecraft_entity", "Minecraft Bow and arrow weapon", ["bow", "arrow"]),
    ("axe", "tool", "minecraft_entity", "Minecraft Diamond Axe Netherite Axe tool", ["diamond axe", "netherite axe", "iron axe", "axe"]),
    ("shovel", "tool", "minecraft_entity", "Minecraft Diamond Shovel tool", ["shovel"]),
    ("hoe", "tool", "minecraft_entity", "Minecraft Netherite Hoe tool", ["hoe"]),
    ("flint_and_steel", "tool", "minecraft_entity", "Minecraft Flint and Steel fire lighter", ["flint and steel"]),
    ("fishing_rod", "tool", "minecraft_entity", "Minecraft Fishing Rod item", ["fishing rod"]),
    ("spyglass", "tool", "minecraft_entity", "Minecraft Spyglass copper telescope", ["spyglass"]),
    ("water_bucket", "tool", "minecraft_entity", "Minecraft Water Bucket item", ["water bucket", "bucket"]),
    ("netherite_armor", "tool", "minecraft_entity", "Minecraft Netherite Armor full set", ["netherite armor", "diamond armor", "armor"]),

    # --- Iconic Blocks, Items & Lore Relics ---
    ("ghast_tear", "item", "minecraft_entity", "Minecraft Ghast Tear teardrop item", ["ghast tear", "ghast tears", "tears", "tear"]),
    ("ender_pearl", "item", "minecraft_entity", "Minecraft Ender Pearl item", ["ender pearl", "ender pearls"]),
    ("eye_of_ender", "item", "minecraft_entity", "Minecraft Eye of Ender green", ["eye of ender"]),
    ("diamond", "item", "minecraft_entity", "Minecraft Diamond gem ore block", ["diamond", "diamonds", "diamond ore"]),
    ("emerald", "item", "minecraft_entity", "Minecraft Emerald gem villager", ["emerald", "emeralds"]),
    ("netherite", "item", "minecraft_entity", "Minecraft Netherite Ingot Ancient Debris", ["netherite", "ancient debris", "netherite ingot"]),
    ("gold", "item", "minecraft_entity", "Minecraft Gold Ingot block golden", ["gold", "golden", "gold ingot", "gold block"]),
    ("obsidian", "item", "minecraft_entity", "Minecraft Obsidian Crying Obsidian block", ["crying obsidian", "obsidian"]),
    ("bedrock", "item", "minecraft_entity", "Minecraft Bedrock unbreakable block", ["bedrock"]),
    ("redstone", "item", "minecraft_entity", "Minecraft Redstone dust circuit contraption", ["redstone", "command block"]),
    ("tnt", "item", "minecraft_entity", "Minecraft TNT explosive block", ["tnt", "explosion"]),
    ("sculk", "item", "minecraft_entity", "Minecraft Sculk Sensor Shrieker Catalyst", ["sculk", "sculk sensor", "sculk shrieker", "sculk catalyst"]),
    ("beacon", "item", "minecraft_entity", "Minecraft Beacon glowing beam block", ["beacon"]),
    ("enchanting_table", "item", "minecraft_entity", "Minecraft Enchanting Table bookshelves", ["enchanting table", "enchantment", "enchanted"]),
    ("anvil", "item", "minecraft_entity", "Minecraft Anvil iron block", ["anvil"]),
    ("brewing_stand", "item", "minecraft_entity", "Minecraft Brewing Stand potions", ["brewing stand", "potion", "potions"]),
    ("music_disc", "item", "minecraft_entity", "Minecraft Music Disc 11 13 C418 item", ["music disc", "disc 11", "disc 13", "disc 5"]),
    ("cobweb", "item", "minecraft_entity", "Minecraft Cobweb block mineshaft", ["cobweb", "cobwebs", "web"]),
    ("minecart", "item", "minecraft_entity", "Minecraft Minecart rails track chest", ["minecart", "rails", "rail track"]),
    ("torch", "item", "minecraft_entity", "Minecraft Torch Soul Torch lantern", ["soul lantern", "soul torch", "lantern", "torch"]),
    ("soul_sand", "item", "minecraft_entity", "Minecraft Soul Sand faces nether block", ["soul sand", "soul soil"]),
    ("water", "item", "minecraft_scene", "Minecraft Water block river rain splash", ["water", "rain"]),
    ("lava", "item", "minecraft_scene", "Minecraft Lava pool lake nether", ["lava"]),
    ("lightning", "item", "minecraft_scene", "Minecraft Lightning bolt thunder storm", ["lightning", "thunder"]),
    ("poppy", "item", "minecraft_entity", "Minecraft Poppy red flower iron golem", ["poppy", "flower", "rose"]),
    ("golden_apple", "item", "minecraft_entity", "Minecraft Enchanted Golden Apple notch apple", ["golden apple", "notch apple", "god apple"]),
    ("ominous_bottle", "item", "minecraft_entity", "Minecraft Ominous Bottle Bad Omen effect", ["bad omen", "ominous bottle", "raid omen", "trial omen"]),
    ("trial_key", "item", "minecraft_entity", "Minecraft Trial Key Ominous Vault", ["trial key", "vault"]),
    ("heavy_core", "item", "minecraft_entity", "Minecraft Heavy Core block item", ["heavy core"]),
    ("dragon_egg", "item", "minecraft_entity", "Minecraft Dragon Egg item", ["dragon egg"]),
    ("chest", "item", "minecraft_entity", "Minecraft Treasure Chest Ender Chest block", ["ender chest", "chest", "treasure"]),
]

TAXONOMY_BY_ID: dict[str, dict[str, str]] = {}
_ALIAS_TO_ENTRY: dict[str, dict[str, str]] = {}
_COMPILED_PATTERNS: list[tuple[re.Pattern[str], dict[str, str]]] = []

_TEMP_ALIAS_LIST: list[tuple[str, dict[str, str]]] = []
for cid, mc_cat, asset_role, query, aliases in _RAW_TAXONOMY:
    entry = {
        "id": cid,
        "label": cid.replace("_", " ").title(),
        "mc_category": mc_cat,
        "asset_role": asset_role,
        "query": query,
    }
    TAXONOMY_BY_ID[cid] = entry
    for al in set([cid.replace("_", " "), cid] + aliases):
        clean_al = al.lower().strip()
        if clean_al:
            _ALIAS_TO_ENTRY[clean_al] = entry
            _TEMP_ALIAS_LIST.append((clean_al, entry))

# Match longest phrases first ("abandoned mineshaft" before "mineshaft", "diamond pickaxe" before "diamond")
_TEMP_ALIAS_LIST.sort(key=lambda x: len(x[0]), reverse=True)
for alias, entry in _TEMP_ALIAS_LIST:
    pat = re.compile(r"(?<![a-z0-9_])" + re.escape(alias) + r"(?![a-z0-9_])", re.I)
    _COMPILED_PATTERNS.append((pat, entry))

MC_CATEGORY_LABELS = {
    "mob": "Mob / Entity",
    "structure": "Structure",
    "biome": "Biome",
    "tool": "Tool / Weapon",
    "item": "Block / Item",
    "dimension": "Dimension",
    "character": "Main Character",
    "meme": "Meme Reaction",
    "other": "General Asset",
}


def extract_minecraft_subjects(text: str) -> list[dict[str, str]]:
    """Scan any script beat, spoken phrase, or visual cue for exact Minecraft mobs/structures/biomes/tools/items."""
    if not text or not text.strip():
        return []
    low = text.lower()
    hits: list[tuple[int, dict[str, str]]] = []
    seen_ids: set[str] = set()
    occupied_spans: list[tuple[int, int]] = []

    for pat, entry in _COMPILED_PATTERNS:
        if entry["id"] in seen_ids:
            continue
        m = pat.search(low)
        if not m:
            continue
        s, e = m.span()
        # Avoid smaller alias matching inside an already matched longer phrase
        if any(not (e <= os_s or s >= os_e) for os_s, os_e in occupied_spans):
            continue
        occupied_spans.append((s, e))
        seen_ids.add(entry["id"])
        hits.append((s, entry))

    hits.sort(key=lambda x: x[0])
    return [h[1] for h in hits]


def query_for_subject(term: str) -> dict[str, str]:
    """Resolve an arbitrary Minecraft word/entity key to its canonical taxonomy metadata and search query."""
    clean = re.sub(r"[_\-]+", " ", str(term or "")).strip().lower()
    if clean in _ALIAS_TO_ENTRY:
        return dict(_ALIAS_TO_ENTRY[clean])
    under = clean.replace(" ", "_")
    if under in TAXONOMY_BY_ID:
        return dict(TAXONOMY_BY_ID[under])
    subjects = extract_minecraft_subjects(clean)
    if subjects:
        return dict(subjects[0])
    q = clean if "minecraft" in clean else f"Minecraft {clean}".strip()
    mc_cat = "structure" if any(w in clean for w in ("temple", "city", "biome", "cave", "forest", "fortress", "portal", "mineshaft", "village")) else (
        "tool" if any(w in clean for w in ("sword", "pickaxe", "axe", "shovel", "hoe", "armor", "bow", "shield", "trident", "tool")) else "mob"
    )
    role = "minecraft_scene" if mc_cat in ("structure", "biome", "dimension") else "minecraft_entity"
    return {
        "id": under or "minecraft_asset",
        "label": (clean or "Minecraft Asset").title(),
        "mc_category": mc_cat,
        "asset_role": role,
        "query": q,
    }


def classify_minecraft_image_meta(
    caption: str = "",
    file_name: str = "",
    keywords: list[str] | None = None,
    current_role: str = "",
) -> dict[str, Any]:
    """Identify Minecraft mob/structure/biome/tool/item category & normalized tags for an image asset."""
    kws = [str(k).lower().strip() for k in (keywords or []) if str(k).strip()]
    combined = f"{file_name} {caption} {' '.join(kws)}".replace("_", " ").replace("-", " ")
    subjects = extract_minecraft_subjects(combined)

    cur_role = (current_role or "").lower().strip()
    if cur_role == "main_character":
        mc_cat = "character"
        role = "main_character"
    elif cur_role == "character_sheet":
        mc_cat = "character"
        role = "character_sheet"
    elif cur_role == "meme_reaction":
        mc_cat = "meme"
        role = "meme_reaction"
    elif subjects:
        primary = subjects[0]
        mc_cat = primary["mc_category"]
        role = cur_role if cur_role in ("minecraft_entity", "minecraft_scene") else primary["asset_role"]
    else:
        low_comb = combined.lower()
        if any(w in low_comb for w in ("meme", "reaction", "laugh", "crying", "bruh", "skull", "gigachad", "shocked cat", "spiderman")):
            mc_cat = "meme"
            role = "meme_reaction"
        elif any(w in low_comb for w in ("biome", "forest", "cave", "temple", "monument", "city", "fortress", "landscape", "village", "mineshaft")):
            mc_cat = "structure"
            role = "minecraft_scene"
        elif any(w in low_comb for w in ("sword", "pickaxe", "axe", "shovel", "bow", "armor", "trident", "elytra", "totem")):
            mc_cat = "tool"
            role = "minecraft_entity"
        elif cur_role == "minecraft_entity":
            mc_cat = "mob"
            role = "minecraft_entity"
        elif cur_role == "minecraft_scene":
            mc_cat = "structure"
            role = "minecraft_scene"
        else:
            mc_cat = "other"
            role = cur_role or "other"

    enriched_kws = list(kws)
    for sub in subjects:
        for t in [sub["id"], sub["id"].replace("_", " "), sub["mc_category"]]:
            if t not in enriched_kws:
                enriched_kws.append(t)
    if subjects and "minecraft" not in enriched_kws:
        enriched_kws.append("minecraft")

    return {
        "mc_category": mc_cat,
        "asset_role": role,
        "subjects": [s["id"] for s in subjects],
        "keywords": enriched_kws[:16],
    }
