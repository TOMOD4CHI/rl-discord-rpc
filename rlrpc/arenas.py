"""Internal map name -> display name. Unknown names fall back to a prettifier."""
import re

ARENAS = {
    "stadium_p": "DFH Stadium", "stadium_day_p": "DFH Stadium (Day)",
    "stadium_foggy_p": "DFH Stadium (Stormy)", "stadium_winter_p": "DFH Stadium (Snowy)",
    "stadium_race_day_p": "DFH Stadium (Circuit)",
    "eurostadium_p": "Mannfield", "eurostadium_night_p": "Mannfield (Night)",
    "eurostadium_rainy_p": "Mannfield (Stormy)", "eurostadium_snownight_p": "Mannfield (Snowy)",
    "park_p": "Beckwith Park", "park_night_p": "Beckwith Park (Midnight)",
    "park_rainy_p": "Beckwith Park (Stormy)",
    "cs_p": "Champions Field", "cs_day_p": "Champions Field (Day)",
    "utopiastadium_p": "Utopia Coliseum", "utopiastadium_dusk_p": "Utopia Coliseum (Dusk)",
    "utopiastadium_snow_p": "Utopia Coliseum (Snowy)",
    "trainstation_p": "Urban Central", "trainstation_night_p": "Urban Central (Night)",
    "trainstation_dawn_p": "Urban Central (Dawn)",
    "underwater_p": "AquaDome", "wasteland_s_p": "Wasteland", "wasteland_night_s_p": "Wasteland (Night)",
    "neotokyo_standard_p": "Neo Tokyo", "arc_standard_p": "Starbase ARC",
    "farm_p": "Farmstead", "chn_stadium_p": "Forbidden Temple", "beach_p": "Salty Shores",
    "music_p": "Neon Fields", "outlaw_p": "Deadeye Canyon", "street_p": "Sovereign Heights",
    "ff_dusk_p": "Estadio Vida", "throwbackstadium_p": "Throwback Stadium",
    "hoopsstadium_p": "Dunk House", "shattershot_p": "Core 707",
}

# GameInfo_<X>_TA -> mode label
MODES = {
    "soccar": "Soccar", "basketball": "Hoops", "hockey": "Snow Day", "items": "Rumble",
    "breakout": "Dropshot", "godball": "Heatseeker", "football": "Gridiron",
    "knockout": "Knockout Bash", "replay": "Replay",
}


def training_label(kind: str) -> str | None:
    """Map a Launch.log game-info kind to a training label, or None if it isn't training."""
    k = kind.lower()
    if "editor" in k or "training" in k:  # custom training packs (GameInfo_*Editor*/Training*)
        return "Custom Training"
    if k == "freeplay":
        return "Free Play"
    if k == "tutorial":
        return "Training"
    return None


def arena_name(raw: str | None) -> str:
    if not raw:
        return ""
    key = raw.strip().lower()
    if key in ARENAS:
        return ARENAS[key]
    if " " in raw:  # already a display name
        return raw
    base = re.sub(r"_p$", "", raw, flags=re.I).replace("_", " ")
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", base).title()


def is_menu_map(raw: str) -> bool:
    return raw.lower().startswith("menu_") or raw.lower() in {"entry", "init"}
