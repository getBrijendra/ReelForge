"""The vocabulary of cuts make_video.py can use between two frames.

ffmpeg's xfade filter ships 58 named transitions. They are cheap and safe, but
they all read as "slideshow" - a wipe is a wipe. Two things get past that
without leaving the ffmpeg binary the imageio-ffmpeg wheel already provides:

  gl         xfade's `transition=custom`, an expression run once per pixel per
             plane. Enough to rebuild what the gl-transitions shader collection
             is known for - warps, glitches, ripples - but priced accordingly:
             see SLOW_TRANSITIONS below.
  cinematic  a named xfade with a blur ramped across the cut. This is how a
             whip pan is actually made, and because the blurring is done by C
             rather than by the expression parser it roughly doubles an encode
             instead of multiplying it - a 17 frame 9:16 deck goes from about
             45 seconds on plain fades to about 90.

Every transition here consumes exactly `fade` seconds, no more. That matters:
make_video.py budgets one overlap per cut and stretches the frame holds to hand
those seconds back to the narration, so a transition that ran long would walk
the picture off the voice track.
"""

from __future__ import annotations

import math

# The named transitions ffmpeg already knows. Order follows `ffmpeg -h
# filter=xfade` so it is easy to diff against a future build.
XFADE_NAMES = (
    "fade", "wipeleft", "wiperight", "wipeup", "wipedown", "slideleft",
    "slideright", "slideup", "slidedown", "circlecrop", "rectcrop",
    "distance", "fadeblack", "fadewhite", "radial", "smoothleft",
    "smoothright", "smoothup", "smoothdown", "circleopen", "circleclose",
    "vertopen", "vertclose", "horzopen", "horzclose", "dissolve",
    "pixelize", "diagtl", "diagtr", "diagbl", "diagbr", "hlslice",
    "hrslice", "vuslice", "vdslice", "hblur", "fadegrays", "wipetl",
    "wipetr", "wipebl", "wipebr", "squeezeh", "squeezev", "zoomin",
    "fadefast", "fadeslow", "hlwind", "hrwind", "vuwind", "vdwind",
    "coverleft", "coverright", "coverup", "coverdown", "revealleft",
    "revealright", "revealup", "revealdown",
)

DEFAULT_TRANSITION = "fade"


# --------------------------------------------------------------------------
# gl: transitions written as an xfade expression
# --------------------------------------------------------------------------
# xfade evaluates `expr` once per pixel per plane, with X, Y, W, H, the plane
# index PLANE, the progress P from 0 to 1, and a0..a2 / b0..b2 to read a pixel
# of the outgoing and incoming frame.
#
# Note what is NOT available: ffmpeg's expression evaluator has st()/ld()
# registers, and inside xfade they do not work - an expression that stores a
# coordinate and reads it back returns garbage, and the cut comes out as
# coloured noise that no encoder can compress. Everything below therefore
# repeats its subexpressions instead of storing them, and the repetition is
# done in Python so each transition still reads as one formula.


def _tap(src: str, x: str, y: str) -> str:
    """One pixel of `src` ('a' outgoing, 'b' incoming) at (x, y).

    There is no accessor that takes the plane as an argument, so every read is
    a three way switch on PLANE - which is why the coordinates appear three
    times. make_video.py runs these in gbrp for a related reason: on yuv420p
    the chroma planes are half size, and sampling them with full frame X/Y
    coordinates tears the colour off the picture.
    """
    xs, ys = f"clip({x},0,W-1)", f"clip({y},0,H-1)"
    return (f"if(eq(PLANE,0),{src}0({xs},{ys}),"
            f"if(eq(PLANE,1),{src}1({xs},{ys}),{src}2({xs},{ys})))")


def _mix(a: str, b: str, t: str = "P") -> str:
    """Blend the outgoing pixel into the incoming one."""
    return f"({a})*(1-({t}))+({b})*({t})"


# Progress is P, 0 at the start of the cut and 1 at the end. sin(P*PI) is the
# shape most of these want: nothing at either end, everything in the middle.
# Two samples per pixel is the budget - each extra tap is another pass over
# every pixel of every plane, and that is what makes these expensive.

def _crosswarp() -> str:
    """Both frames stretch past each other horizontally."""
    return _mix(_tap("a", "X+W*0.40*P", "Y"),
                _tap("b", "X-W*0.40*(1-P)", "Y"))


def _directionalwarp() -> str:
    """The same pull, on the diagonal."""
    return _mix(_tap("a", "X+W*0.30*P", "Y+H*0.30*P"),
                _tap("b", "X-W*0.30*(1-P)", "Y-H*0.30*(1-P)"))


def _crosszoom() -> str:
    """The old frame pushes into the lens as the new one settles back."""
    za, zb = "(1+0.45*P)", "(1+0.45*(1-P))"
    return _mix(_tap("a", f"W/2+(X-W/2)/{za}", f"H/2+(Y-H/2)/{za}"),
                _tap("b", f"W/2+(X-W/2)/{zb}", f"H/2+(Y-H/2)/{zb}"))


def _glitch() -> str:
    """Torn horizontal bands and a channel split, hiding a hard cut."""
    amp = "sin(P*PI)"
    # A hash, not ffmpeg's random(): the same band has to land in the same
    # place for all three planes, or the tear fringes instead of shifting.
    band = "mod(abs(sin(floor(Y/max(H/24,1))*12.9898)*43758.5453),1)"
    shift = (f"X+({band}-0.5)*W*0.35*{amp}"
             f"+if(eq(PLANE,2),18,if(eq(PLANE,0),0,-18))*{amp}")
    return f"if(lt(P,0.5),{_tap('a', shift, 'Y')},{_tap('b', shift, 'Y')})"


def _ripple() -> str:
    """A ring pushed out from the centre, both frames riding it."""
    d = "max(hypot(X-W/2,Y-H/2),1)"
    k = f"(sin(P*PI)*26*sin({d}/16-P*14)/{d})"
    x, y = f"X+(X-W/2)*{k}", f"Y+(Y-H/2)*{k}"
    return _mix(_tap("a", x, y), _tap("b", x, y))


def _swirl() -> str:
    """A twist about the centre that unwinds as the new frame arrives."""
    ang = "(sin(P*PI)*2.2*max(0,1-hypot(X-W/2,Y-H/2)/(min(W,H)/2)))"
    return _mix(
        _tap("a", f"W/2+(X-W/2)*cos({ang})-(Y-H/2)*sin({ang})",
                  f"H/2+(X-W/2)*sin({ang})+(Y-H/2)*cos({ang})"),
        _tap("b", f"W/2+(X-W/2)*cos(-{ang})-(Y-H/2)*sin(-{ang})",
                  f"H/2+(X-W/2)*sin(-{ang})+(Y-H/2)*cos(-{ang})"))


def _burn() -> str:
    """A crossfade that glows through hot before it resolves.

    The tint is per plane and assumes gbrp order - plane 0 green, 1 blue,
    2 red - which is the format make_video.py runs these in.
    """
    base = _mix(_tap("a", "X", "Y"), _tap("b", "X", "Y"))
    tint = "if(eq(PLANE,2),1,if(eq(PLANE,0),0.55,0.12))"
    return f"min(255,{base}+pow(sin(P*PI),1.5)*230*{tint})"


def _windowslice() -> str:
    """Vertical slats, each one staggered a little behind the last."""
    cell = "max(W/12,1)"
    edge = (f"clip((P*1.30-mod(X,{cell})/{cell}*0.85"
            f"-floor(X/{cell})/12*0.25)*8,0,1)")
    return _mix(_tap("a", "X", "Y"), _tap("b", "X", "Y"), edge)


def _polkadots() -> str:
    """Dots opening on a grid, sweeping in from the top left."""
    cell = "max(W/14,1)"
    d = (f"hypot(X-(floor(X/{cell})+0.5)*{cell},"
         f"Y-(floor(Y/{cell})+0.5)*{cell})/({cell}*0.62)")
    grown = "clip((P*1.7-X/W*0.3-Y/H*0.3)*1.25,0,1.45)"
    mask = f"clip(({grown}-{d})*6,0,1)"
    return _mix(_tap("a", "X", "Y"), _tap("b", "X", "Y"), mask)


def _morph() -> str:
    """Each frame pulled toward the other along their difference.

    The displacement is read from plane 0 only and reused for all three: a
    per plane field would drag the channels apart and fringe every edge.
    """
    shift = "((a0(X,Y)-b0(X,Y))/255*W*0.10*sin(P*PI))"
    return _mix(_tap("a", f"X+{shift}*P", "Y"),
                _tap("b", f"X-{shift}*(1-P)", "Y"))


CUSTOM_EXPRS: dict[str, str] = {
    "crosswarp": _crosswarp(),
    "directionalwarp": _directionalwarp(),
    "crosszoom": _crosszoom(),
    "glitch": _glitch(),
    "ripple": _ripple(),
    "swirl": _swirl(),
    "burn": _burn(),
    "windowslice": _windowslice(),
    "polkadots": _polkadots(),
    "morph": _morph(),
}


# --------------------------------------------------------------------------
# cinematic: a named xfade with a blur ramped across the cut
# --------------------------------------------------------------------------
# The blur is what sells a whip pan, and doing it inside the expression would
# mean five samples per pixel instead of two.
#
# It is applied once for the whole video rather than once per cut. A filter
# instance takes a frame sized working buffer the moment the graph is built -
# `enable` decides whether it does any work, not whether it allocates - so a
# per cut ramp puts a hundred buffers in a seventeen frame deck and ffmpeg
# gives up with ENOMEM before it encodes anything. Here each blur level is a
# single instance switched on across every cut that wants it, which costs the
# same handful of buffers whether the deck is five frames or fifty.
BLUR_LEVELS = 3

# dblur's angle is measured so that 0 smears horizontally and 90 vertically -
# the opposite of the reading you might expect, and worth stating because a
# whip pan blurred across its own direction of travel just looks soft.
HORIZONTAL, VERTICAL = 0, 90

# name -> the xfade it is built on, and the blurs it asks for as (angle, peak).
_COMPOSITE_SPECS: dict[str, tuple[str, tuple[tuple[int, int], ...]]] = {
    "whipleft": ("slideleft", ((HORIZONTAL, 46),)),
    "whipright": ("slideright", ((HORIZONTAL, 46),)),
    "whipup": ("slideup", ((VERTICAL, 46),)),
    "whipdown": ("slidedown", ((VERTICAL, 46),)),
    # Both axes together read as an ordinary soft blur.
    "blurdissolve": ("fade", ((HORIZONTAL, 30), (VERTICAL, 30))),
    "zoomblur": ("zoomin", ((HORIZONTAL, 24), (VERTICAL, 24))),
    "flash": ("fadewhite", ((HORIZONTAL, 14), (VERTICAL, 14))),
}
_COMPOSITE_SPECS["whip"] = _COMPOSITE_SPECS["whipleft"]
COMPOSITES = frozenset(_COMPOSITE_SPECS)


def blur_steps(blurs: list[tuple[int, int, float, float]],
               label: str, levels: int = BLUR_LEVELS) -> tuple[list[str], str]:
    """The blur pass for every cut that asked for one, as a single chain.

    `blurs` is what build() collected: (angle, peak, start, end) per cut. Cuts
    sharing an angle and a peak share their filter instances and differ only in
    when those are switched on, so the instance count is set by how many
    distinct transitions were used, never by how many frames there are.

    Each level covers a slice at both ends of the cut - light at the edges,
    heaviest across the middle - which is a ramp up and back down drawn with
    `levels` instances rather than twice that many.
    """
    if not blurs:
        return [], label

    groups: dict[tuple[int, int], list[tuple[float, float]]] = {}
    for angle, peak, start, end in blurs:
        groups.setdefault((angle, peak), []).append((start, end))

    chain = []
    for (angle, peak), spans in sorted(groups.items()):
        for level in range(levels):
            radius = max(1, round(peak * math.sin(math.pi * (level + 0.5)
                                                  / (2 * levels))))
            windows = []
            for start, end in spans:
                width = (end - start) / (2 * levels)
                # The slice this far in from the start, and its mirror at the
                # end. Half open so a frame on a boundary is blurred once.
                for low in (start + width * level, end - width * (level + 1)):
                    windows.append(f"gte(t,{low:.4f})*lt(t,{low + width:.4f})")
            chain.append(f"dblur=angle={angle}:radius={radius}"
                         f":enable='{'+'.join(windows)}'")
    return [f"[{label}]" + ",".join(chain) + "[vblur]"], "vblur"


# --------------------------------------------------------------------------

# "calm" keeps the eye on the diagram - nothing here throws the frame across
# the screen or strobes it. "lively" moves the whole frame. "cinematic" is the
# blurred cuts above, and is cheap enough to be the default shuffle. "gl" is
# the expression set, which looks the best and costs the most. "all" is every
# name ffmpeg offers, including the ones that look like a rendering fault on a
# still.
TRANSITION_POOLS: dict[str, tuple[str, ...]] = {
    "calm": (
        "fade", "fadeslow", "fadeblack", "dissolve", "radial",
        "smoothleft", "smoothright", "smoothup", "smoothdown",
        "circleopen", "circleclose",
    ),
    "lively": (
        "wipeleft", "wiperight", "wipeup", "wipedown",
        "slideleft", "slideright", "slideup", "slidedown",
        "coverleft", "coverright", "coverup", "coverdown",
        "revealleft", "revealright", "revealup", "revealdown",
        "circlecrop", "rectcrop", "horzopen", "horzclose",
        "vertopen", "vertclose", "squeezeh", "squeezev", "zoomin",
        "diagtl", "diagtr", "diagbl", "diagbr",
    ),
    "cinematic": (
        "whipleft", "whipright", "whipup", "whipdown",
        "blurdissolve", "zoomblur", "flash",
        "smoothleft", "smoothright", "fadeslow", "circleopen",
    ),
    "gl": tuple(CUSTOM_EXPRS),
    "all": XFADE_NAMES,
}
# "random" is the name people reach for first, so point it at the pool worth
# getting for free. Ask for "calm" by name for the older, quieter cut.
TRANSITION_POOLS["random"] = TRANSITION_POOLS["cinematic"]

TRANSITION_NAMES = frozenset(XFADE_NAMES) | frozenset(CUSTOM_EXPRS) | frozenset(COMPOSITES)

# Roughly half a minute per cut at 1080x1920 rather than a second or two, so
# make_video.py warns before spending it.
SLOW_TRANSITIONS = frozenset(CUSTOM_EXPRS)


def needs_rgb(names) -> bool:
    """Whether any of these has to run on full size planes, i.e. gbrp."""
    return any(name in CUSTOM_EXPRS for name in names)


def slow(names) -> list[str]:
    """The chosen transitions that are priced per pixel, in order, deduped."""
    return sorted({name for name in names if name in SLOW_TRANSITIONS})


def build(name: str, in_a: str, in_b: str, out: str, fade: float,
          offset: float) -> tuple[list[str], list[tuple[int, int, float, float]]]:
    """One cut, labelled [in_a][in_b] -> [out].

    Hands back the filter steps and any blurs the cut wants laid over it as
    (angle, peak, start, end). Collect those across every cut and pass the lot
    to blur_steps() once - see the note there on why they are not applied here.
    """
    if name in COMPOSITES:
        transition, wants = _COMPOSITE_SPECS[name]
        return (
            [f"[{in_a}][{in_b}]xfade=transition={transition}"
             f":duration={fade:.3f}:offset={offset:.3f}[{out}]"],
            [(angle, peak, offset, offset + fade) for angle, peak in wants],
        )
    if name in CUSTOM_EXPRS:
        spec = f"transition=custom:expr='{CUSTOM_EXPRS[name]}'"
    elif name in TRANSITION_NAMES:
        spec = f"transition={name}"
    else:
        raise KeyError(name)
    return ([f"[{in_a}][{in_b}]xfade={spec}"
             f":duration={fade:.3f}:offset={offset:.3f}[{out}]"], [])
