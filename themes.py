"""Colour themes for make_diagrams.py.

A theme is one palette. The renderer turns it into CSS custom properties for the
card and stick-figure frames, and into mermaid `themeVariables` for the mermaid
frames, so every frame in a project looks like it came out of the same deck.

    python make_diagrams.py project-day6 --theme midnight
    python -c "import themes; themes.preview()"    # list what is available
"""

from __future__ import annotations

# Every theme carries the same keys, so the renderer never has to guess:
#   bg        page background
#   bg_alt    second background, used for the vignette / gradient end
#   surface   node and panel fill
#   surface_2 secondary node fill
#   line      strokes, arrows, borders
#   ink       primary text
#   muted     secondary text, captions, footers
#   primary   the colour that carries the idea (headline, key node)
#   accent    the colour that interrupts (highlight, the "one thing to notice")
#   hues      six harmonious colours for frames that need more than two:
#             a scene with five figures, an illustration with five parts.
#             Ordered, so hues[0] reads as the most important. They are
#             chosen against this theme's own background, which is why they
#             belong to the theme rather than to the renderer.
#   dark      True when the palette is light-on-dark
#   texture   how the frame background is drawn (one of TEXTURES); rendered
#             procedurally by render/backgrounds.mjs, so no image assets.
#             `get(name, texture=...)` can pair any palette with any texture.
TEXTURES: tuple[str, ...] = ("wash", "crumpled", "grain-mesh", "grid", "dots", "chalk")

THEMES: dict[str, dict] = {
    "midnight": {
        "bg": "#0B1020", "bg_alt": "#131A33", "surface": "#1B2340",
        "surface_2": "#232E52", "line": "#4C5B8C", "ink": "#F2F5FF",
        "muted": "#9AA7CC", "primary": "#7AA2FF", "accent": "#FFC46B",
        "hues": [
            "#7AA2FF", "#FFC46B", "#6EE7B7",
            "#F472B6", "#A78BFA", "#38BDF8",
        ],
        "dark": True, "texture": "wash",
    },
    "ember": {
        "bg": "#150C0C", "bg_alt": "#2A1414", "surface": "#301A18",
        "surface_2": "#40211E", "line": "#8C4A3C", "ink": "#FFF3EC",
        "muted": "#D2A08C", "primary": "#FF8A5B", "accent": "#FFD166",
        "hues": [
            "#FF8A5B", "#FFD166", "#FFA9A9",
            "#C08CF0", "#7FD8C0", "#F45B9B",
        ],
        "dark": True, "texture": "wash",
    },
    "forest": {
        "bg": "#08150F", "bg_alt": "#0F2419", "surface": "#14301F",
        "surface_2": "#1B3E28", "line": "#3F7A56", "ink": "#EFFCF3",
        "muted": "#9CC7AE", "primary": "#5FD39A", "accent": "#F0C36A",
        "hues": [
            "#5FD39A", "#F0C36A", "#7FD1F0",
            "#F58BA8", "#BFA6F5", "#9AE66E",
        ],
        "dark": True, "texture": "wash",
    },
    "neon": {
        "bg": "#07070F", "bg_alt": "#12122A", "surface": "#181832",
        "surface_2": "#20204A", "line": "#5B5BFF", "ink": "#F6F6FF",
        "muted": "#A0A0D0", "primary": "#00E5FF", "accent": "#FF3DDB",
        "hues": [
            "#00E5FF", "#FF3DDB", "#7CFF6B",
            "#FFE24D", "#8A7BFF", "#FF8A3D",
        ],
        "dark": True, "texture": "wash",
    },
    "paper": {
        "bg": "#FBF7F0", "bg_alt": "#F1EADD", "surface": "#FFFFFF",
        "surface_2": "#F3ECE0", "line": "#3A3226", "ink": "#1C1813",
        "muted": "#6B6154", "primary": "#B4522A", "accent": "#2E6F6B",
        "hues": [
            "#B4522A", "#2E6F6B", "#3B5BA5",
            "#8A6D1F", "#8C3B6B", "#2F7A3E",
        ],
        "dark": False, "texture": "wash",
    },
    "sunrise": {
        "bg": "#FFF6EC", "bg_alt": "#FFE6CF", "surface": "#FFFFFF",
        "surface_2": "#FFEEDC", "line": "#8A4B24", "ink": "#2B1A0E",
        "muted": "#7A5A44", "primary": "#E4572E", "accent": "#2274A5",
        "hues": [
            "#E4572E", "#2274A5", "#C9820A",
            "#7A4CA0", "#2E8B6B", "#C43E6E",
        ],
        "dark": False, "texture": "wash",
    },
    "slate": {
        "bg": "#F4F6F8", "bg_alt": "#E5E9EF", "surface": "#FFFFFF",
        "surface_2": "#EDF1F6", "line": "#4A5568", "ink": "#1A202C",
        "muted": "#5F6B7C", "primary": "#2B6CB0", "accent": "#D53F8C",
        "hues": [
            "#2B6CB0", "#D53F8C", "#2F855A",
            "#B7791F", "#6B46C1", "#0F8B8D",
        ],
        "dark": False, "texture": "wash",
    },
    "mono": {
        "bg": "#0A0A0A", "bg_alt": "#161616", "surface": "#1C1C1C",
        "surface_2": "#262626", "line": "#7A7A7A", "ink": "#FAFAFA",
        "muted": "#A3A3A3", "primary": "#FFFFFF", "accent": "#FFD400",
        "hues": [
            "#FFFFFF", "#FFD400", "#C8C8C8",
            "#9A9A9A", "#E4E4E4", "#767676",
        ],
        "dark": True, "texture": "wash",
    },
    "crumpled": {
        "bg": "#F4F1EA", "bg_alt": "#E4DED2", "surface": "#FFFFFF",
        "surface_2": "#ECE7DD", "line": "#33302B", "ink": "#1E1C19",
        "muted": "#615B52", "primary": "#C2410C", "accent": "#0F766E",
        "hues": [
            "#C2410C", "#0F766E", "#1D4ED8",
            "#A16207", "#9D174D", "#15803D",
        ],
        "dark": False, "texture": "crumpled",
    },
    "kraft": {
        "bg": "#C9A57A", "bg_alt": "#B48D60", "surface": "#F6EBDC",
        "surface_2": "#E3CFB4", "line": "#3B2614", "ink": "#24170B",
        "muted": "#4F3720", "primary": "#8E1B12", "accent": "#123F5C",
        "hues": [
            "#8E1B12", "#123F5C", "#2F5D1E",
            "#5B2A6E", "#6B4A00", "#8A3A00",
        ],
        "dark": False, "texture": "crumpled",
    },
    "aurora": {
        "bg": "#0A0B1E", "bg_alt": "#15163A", "surface": "#1A1C42",
        "surface_2": "#24265A", "line": "#5A5FA8", "ink": "#F5F4FF",
        "muted": "#A9AAD6", "primary": "#A78BFA", "accent": "#2DD4BF",
        "hues": [
            "#A78BFA", "#2DD4BF", "#F472B6",
            "#60A5FA", "#FBBF24", "#34D399",
        ],
        "dark": True, "texture": "grain-mesh",
    },
    "pastel": {
        "bg": "#F7F3FB", "bg_alt": "#EDE5F7", "surface": "#FFFFFF",
        "surface_2": "#F3EDFA", "line": "#3D3550", "ink": "#1F1A2E",
        "muted": "#625A75", "primary": "#7C3AED", "accent": "#E8590C",
        "hues": [
            "#7C3AED", "#E8590C", "#0E9F8E",
            "#DB2777", "#2563EB", "#B7791F",
        ],
        "dark": False, "texture": "grain-mesh",
    },
    "blueprint": {
        "bg": "#0B2A4A", "bg_alt": "#103A63", "surface": "#11365C",
        "surface_2": "#174573", "line": "#8FC7F0", "ink": "#F0F8FF",
        "muted": "#A9CBE8", "primary": "#7DD3FC", "accent": "#FDE68A",
        "hues": [
            "#7DD3FC", "#FDE68A", "#FCA5A5",
            "#86EFAC", "#C4B5FD", "#FDBA74",
        ],
        "dark": True, "texture": "grid",
    },
    "notebook": {
        "bg": "#FDFCF7", "bg_alt": "#F2EFE4", "surface": "#FFFFFF",
        "surface_2": "#F5F2E8", "line": "#2F3640", "ink": "#1A1F26",
        "muted": "#5E6670", "primary": "#2B59C3", "accent": "#E03E52",
        "hues": [
            "#2B59C3", "#E03E52", "#2A9D5C",
            "#C77D0A", "#7B4FC9", "#0F8B9C",
        ],
        "dark": False, "texture": "dots",
    },
    "chalkboard": {
        "bg": "#1E2B24", "bg_alt": "#27382F", "surface": "#25352C",
        "surface_2": "#2E4237", "line": "#C9D6CC", "ink": "#F4F1E8",
        "muted": "#B5C2B8", "primary": "#FFF3A3", "accent": "#FF9EB1",
        "hues": [
            "#FFF3A3", "#FF9EB1", "#9EDCFF",
            "#B8F2A6", "#FFC98A", "#D6B8FF",
        ],
        "dark": True, "texture": "chalk",
    },
    "sunshine": {
        "bg": "#FFF8DC", "bg_alt": "#FFE9A8", "surface": "#FFFFFF",
        "surface_2": "#FFF1C4", "line": "#7A4A0A", "ink": "#2A1B05",
        "muted": "#6E5320", "primary": "#E67700", "accent": "#1971C2",
        "hues": [
            "#E67700", "#1971C2", "#C2255C",
            "#2B8A3E", "#7048E8", "#B08900",
        ],
        "dark": False, "texture": "wash",
    },
}

DEFAULT_THEME = "midnight"


def get(name: str | None, texture: str | None = None) -> dict:
    """The palette for `name`, plus its own name under "name".

    `texture` overrides the theme's own background texture.
    """
    key = (name or DEFAULT_THEME).strip().lower()
    if key not in THEMES:
        known = ", ".join(sorted(THEMES))
        raise SystemExit(f"Unknown theme {name!r}. Known themes: {known}")
    theme = {"name": key, **THEMES[key]}
    if texture:
        texture = texture.strip().lower()
        if texture not in TEXTURES:
            raise SystemExit(f"Unknown background {texture!r}. Known: {', '.join(TEXTURES)}")
        theme["texture"] = texture
    return theme


def names() -> list[str]:
    return sorted(THEMES)


def preview() -> None:
    for name in names():
        theme = THEMES[name]
        mode = "dark " if theme["dark"] else "light"
        print(
            f"{name:10s} {mode}  {theme['texture']:10s}  bg {theme['bg']}  ink {theme['ink']}  "
            f"primary {theme['primary']}  accent {theme['accent']}"
        )


if __name__ == "__main__":
    preview()
