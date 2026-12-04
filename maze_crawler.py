"""
Maze crawler for the Pimoroni Galactic Unicorn (53 x 11 LEDs).

One explorer wanders through a hidden maze. The board is split in two:

    +---------------+-+-------------------------------------+
    | first-person  |#|  map of the maze, filled in as the  |
    | view (15x11)  |#|  explorer sees it (37x11)           |
    +---------------+-+-------------------------------------+

  * The VIEW is what the explorer sees, like an old dungeon crawler. Walls
    are coloured by where they are in the maze (the colour drifts slowly
    across it), and the pillars where walls meet are darker, so walls look
    striped as they slide past. Things fade to black SIGHT_DISTANCE blocks
    away, like carrying a lantern. The exit is a glowing white wall.
  * The MAP starts black. Walls appear as the explorer sees them, and every
    pixel it walks gets a colour of the rainbow, in the order it got there.
    Trail it has backed out of (dead ends) is dimmer. If it can see that a
    passage is a short dead end, it crosses it off (a quick grey flash)
    instead of walking down it.

Each round: carve a new maze (out of sight), explore until the exit is found
(or until everything is explored, see GOAL), celebrate, repeat.

This is a port of maze_crawler.html, where the ideas were tried out. The
maze generators are the same as in maze_explorer.py, which also explains the
layout: cells are on even pixels and the odd pixels between are wall or
passage. The maze here is the size of the map, 37 x 11 (19 x 6 cells).

How the view works (a "raycaster", the trick behind early 3D games):
    For every column of LEDs in the view, shoot a ray from the explorer's
    eye across the maze until it hits a wall. The further away the wall, the
    shorter it's drawn. Do that for every column and you get a 3D-looking
    corridor from nothing but a flat grid.

Buttons (as well as the launcher's):
    VOL + or VOL -   turn the whole picture upside down, for a board mounted
                     the other way up. Remembered in SETTINGS_FILE, which the
                     maze race uses too.

This file works two ways:
  * As an effect for the board's main.py launcher, which sets `graphics`,
    calls init() once, then calls draw() once per frame.
  * Run directly (e.g. "Run current file" in MicroPico), using the code at
    the bottom of the file.
"""

import time
import math
import random
import gc
import sys
import micropython  # for @micropython.native, which makes the busiest functions faster
from machine import Pin
from galactic import GalacticUnicorn

graphics = None  # the launcher (or the bottom of this file) fills this in

# ---- Layout -----------------------------------------------------------------
BOARD_W = GalacticUnicorn.WIDTH    # 53
BOARD_H = GalacticUnicorn.HEIGHT   # 11
VIEW_W = 15                        # the first-person view on the left...
VIEW_H = BOARD_H
MAP_X = VIEW_W + 1                 # ...a one-LED wall, then the map
WIDTH = BOARD_W - MAP_X            # 37: the maze is the size of the map
HEIGHT = BOARD_H                   # 11  (both must be odd)
COLS = (WIDTH + 1) // 2            # 19 maze cells across
ROWS = (HEIGHT + 1) // 2           # 6 maze cells down

# ---- Settings you can tweak -------------------------------------------------
# What a round is about: "exit" (find the exit on the right-hand side) or
# "all" (explore the whole maze and come back to the start).
GOAL = "exit"

# Which maze generator to use: "backtracker", "prim", "wilson", "division",
# "hunt", "eller", or "cycle" (take turns) or "random".
MAZE_STYLE = "cycle"
MAZE_CYCLE = ("backtracker", "prim", "wilson", "division", "hunt", "eller")

# Movement (milliseconds).
MOVE_MS = 230             # walk one pixel forward
TURN_MS = 320             # turn 90 degrees
TURN_AROUND_MS = 520      # turn 180 degrees
DEAD_END_PAUSE_MS = 250   # stop and "look" at a dead end before turning round
SPOTTED_PAUSE_MS = 200    # pause after turning to see a passage is a dead end
BACKTRACK_SPEEDUP = 1.6   # walk faster through places it has already been
STRAIGHT_BIAS = 0.35      # extra chance of carrying straight on at a junction

# The first-person view.
SIGHT_DISTANCE = 5        # how far it can see, in blocks (map pixels)
FOG_CURVE = 0.5           # how light falls off towards SIGHT_DISTANCE (lower = stays bright longer)
WALL_SCALE = 1.05         # wall height at distance 1, as a fraction of the view height
SUBRAYS = 3               # rays per LED column, averaged: smoother, but slower (try 1 or 2)
SIDE_SHADE = 0.82         # walls facing one way are a bit darker than the other
FLOOR_RGB = (40, 30, 55)  # floor colour nearest the explorer (it fades towards the horizon)
FLOOR_TRAIL_LEVEL = 0.55  # the trail on the floor, as a fraction of its map brightness (0 = off)
DOOR_RGB = (255, 245, 215)

# Wall colours: a hue that drifts slowly across the maze, darker pillars.
WALL_HUE_SPREAD = (0.16, 0.10)  # how far the hue drifts along x and along y
PANEL_SV = (0.85, 1.0)          # saturation and brightness of wall panels
PILLAR_SV = (0.55, 0.6)        # ...and of the pillars where walls meet

# The map.
MAP_WALL_RGB = (90, 90, 120)     # every wall it has seen: one plain colour
RAINBOW_COLOURS = 48            # pixels of trail before the rainbow repeats
DEAD_END_LEVEL = 0.4            # brightness of trail it has backed out of
REVEAL_FADE_MS = 350            # newly seen pixels fade in on the map
RULED_OUT_FLASH_RGB = (150, 150, 150)  # dead ends it spots flash, then go black
RULED_OUT_FLASH_MS = 600

# Rounds.
LABEL_HOLD_MS = 1200      # the algorithm's name shows alone this long...
LABEL_FADE_MS = 800       # ...then fades out this long
LABEL_BRIGHTNESS = 200    # 0-255
FADE_IN_MS = 700          # the view fades in at the start of a round
EXIT_WALK_MS = 900        # walking into the light at the exit
CELEBRATE_MS = 3500       # the rainbow flows along the trail this long
REVEAL_WAVE_MS = 25       # per pixel of distance, for the reveal at the end
WIPE_MS = 1500            # how long the wipe across the board takes

# Turning the picture upside down (see the docstring at the top).
UPSIDE_DOWN = True        # the starting value, until a VOL button is pressed
FLIP_BUTTONS = (GalacticUnicorn.SWITCH_VOLUME_UP, GalacticUnicorn.SWITCH_VOLUME_DOWN)
SETTINGS_FILE = "maze_settings.txt"
ERROR_FILE = "maze_crawler_error.txt"  # if it ever crashes, the details are saved here

# Print how long each frame takes to the serial console (for tuning SUBRAYS).
SHOW_FRAME_TIME = False

# ---- What each pixel can be -------------------------------------------------
# The maze is one bytearray with one byte per pixel (index = y*WIDTH + x).
WALL = 0
OPEN = 1
WALKING = 3   # only while generating: Wilson's algorithm's trial walk

# (dx, dy) for right, left, down, up - used by the maze generators.
DIRECTIONS = ((1, 0), (-1, 0), (0, 1), (0, -1))

# The explorer's headings, in clockwise order so +1 is a right turn and -1 a
# left turn. (y goes DOWN the display, so "south" is +y.)
HEADINGS = ((1, 0), (0, 1), (-1, 0), (0, -1))  # east, south, west, north


# ---- Small helpers ----------------------------------------------------------
def hsv_to_rgb(h, s, v):
    """Convert hue/saturation/value (each 0.0-1.0) to an (r, g, b) tuple of 0-255."""
    h = h % 1.0
    i = int(h * 6) % 6
    f = h * 6 - int(h * 6)
    p = v * (1 - s)
    q = v * (1 - f * s)
    t = v * (1 - (1 - f) * s)
    r, g, b = ((v, t, p), (q, v, p), (p, v, t), (p, q, v), (t, p, v), (v, p, q))[i]
    return int(r * 255), int(g * 255), int(b * 255)


def scaled(rgb, k):
    """A colour made brighter or darker: k = 1 is the same, 0 is black."""
    return int(rgb[0] * k), int(rgb[1] * k), int(rgb[2] * k)


def clamp01(v):
    return 0.0 if v < 0 else 1.0 if v > 1 else v


def smooth(t):
    """Ease in and out: starts slowly, speeds up, slows down to stop."""
    return t * t * (3 - 2 * t)


def idx(x, y):
    """Turn an (x, y) maze position into an index into the maze bytearray."""
    return y * WIDTH + x


def in_maze(x, y):
    return 0 <= x < WIDTH and 0 <= y < HEIGHT


def ms_since(t):
    return time.ticks_diff(time.ticks_ms(), t)


# ---- Drawing, the right way up ----------------------------------------------
# Everything is drawn through put() and fill(), so the whole picture can be
# turned upside down in one place. Turning it round (rather than mirroring)
# keeps the view's left on the viewer's left, so turns look right.
upside_down = UPSIDE_DOWN  # replaced by the saved setting in init()


def put(x, y):
    """Light the LED at board position (x, y) with the current pen."""
    if upside_down:
        x, y = BOARD_W - 1 - x, BOARD_H - 1 - y
    graphics.pixel(x, y)


def fill(x, y, w, h):
    """Fill a rectangle of the board with the current pen."""
    if upside_down:
        x, y = BOARD_W - x - w, BOARD_H - y - h
    graphics.rectangle(x, y, w, h)


def rgb_pen(rgb):
    return graphics.create_pen(rgb[0], rgb[1], rgb[2])


# ---- A tiny hand-made font (the same as maze_explorer.py) --------------------
FONT = {
    "A": (".#.", "#.#", "###", "#.#", "#.#"),
    "B": ("##.", "#.#", "##.", "#.#", "##."),
    "C": (".##", "#..", "#..", "#..", ".##"),
    "D": ("##.", "#.#", "#.#", "#.#", "##."),
    "E": ("###", "#..", "##.", "#..", "###"),
    "H": ("#.#", "#.#", "###", "#.#", "#.#"),
    "I": ("###", ".#.", ".#.", ".#.", "###"),
    "K": ("#.#", "#.#", "##.", "#.#", "#.#"),
    "L": ("#..", "#..", "#..", "#..", "###"),
    "M": ("#...#", "##.##", "#.#.#", "#...#", "#...#"),
    "N": ("#..#", "##.#", "#.##", "#..#", "#..#"),
    "O": (".#.", "#.#", "#.#", "#.#", ".#."),
    "P": ("##.", "#.#", "##.", "#..", "#.."),
    "R": ("##.", "#.#", "##.", "#.#", "#.#"),
    "S": (".##", "#..", ".#.", "..#", "##."),
    "T": ("###", ".#.", ".#.", ".#.", ".#."),
    "U": ("#.#", "#.#", "#.#", "#.#", "###"),
    "V": ("#.#", "#.#", "#.#", "#.#", ".#."),
    "W": ("#...#", "#...#", "#.#.#", "##.##", "#...#"),
    "-": ("...", "...", "###", "...", "..."),
    " ": ("..", "..", "..", "..", ".."),
}
FONT_HEIGHT = 5


def glyph(ch):
    return FONT.get(ch, FONT[" "])


def text_width(text):
    """Width in pixels, with one blank column between letters."""
    return sum(len(glyph(ch)[0]) + 1 for ch in text) - 1


def draw_text(text, x, y, pen):
    """Draw text with its top-left at (x, y)."""
    graphics.set_pen(pen)
    for ch in text:
        rows = glyph(ch)
        for row, bits in enumerate(rows):
            for col, bit in enumerate(bits):
                if bit == "#":
                    put(x + col, y + row)
        x += len(rows[0]) + 1


# The algorithm's name, in the middle of the board before each round:
# (text, time it starts fading), or None when nothing is showing.
label = None


def show_label(text):
    global label
    label = (text, time.ticks_add(time.ticks_ms(), LABEL_HOLD_MS))


def draw_label():
    global label
    if label is None:
        return
    text, fade_start = label
    fading_for = ms_since(fade_start)  # negative = not fading yet
    if fading_for >= LABEL_FADE_MS:
        label = None
        return
    level = int(LABEL_BRIGHTNESS * (1 - max(0, fading_for) / LABEL_FADE_MS))
    x = max(0, (BOARD_W - text_width(text)) // 2)
    draw_text(text, x, (BOARD_H - FONT_HEIGHT) // 2, graphics.create_pen(level, level, level))


# ---- The flip button ----------------------------------------------------------
def load_upside_down():
    try:
        with open(SETTINGS_FILE) as f:
            return f.read().strip() == "upside down"
    except OSError:  # no settings saved yet
        return UPSIDE_DOWN


def save_upside_down():
    try:
        with open(SETTINGS_FILE, "w") as f:
            f.write("upside down" if upside_down else "upright")
    except OSError:
        pass  # not being able to save isn't worth crashing over


flip_was_pressed = False


def check_flip_button():
    """Either VOL button turns the picture upside down (or back)."""
    global upside_down, flip_was_pressed
    pressed = any(pin.value() == 0 for pin in flip_pins)  # 0 = pressed
    if pressed and not flip_was_pressed:  # only when it's first pressed down
        upside_down = not upside_down
        save_upside_down()
    flip_was_pressed = pressed


# ---- Maze generation (the same as maze_explorer.py) ---------------------------
# The maze is carved out of sight here, all in one go, so the generators'
# yields (which drive the carving animation in the maze race) are just
# run through, and there are no carving flashes.
def open_up(grid, *pixels):
    """Turn wall pixels into passage."""
    for p in pixels:
        grid[p] = OPEN


def carve_backtracker(grid):
    """
    Carve a maze into `grid` using the "recursive backtracker" algorithm:
    walk randomly to cells we haven't carved yet, knocking down the wall
    between; when stuck, back up until there's somewhere new to go.

    This is a *generator*: after every step (forwards OR backing up) it
    yields the spark's (x, y) so the caller can draw a frame.
    """
    cx, cy = random.randrange(COLS), random.randrange(ROWS)
    grid[idx(cx * 2, cy * 2)] = OPEN
    stack = [(cx, cy)]

    while stack:
        cx, cy = stack[-1]

        # Which neighbouring cells haven't been carved yet?
        options = []
        for dx, dy in DIRECTIONS:
            nx, ny = cx + dx, cy + dy
            if 0 <= nx < COLS and 0 <= ny < ROWS and grid[idx(nx * 2, ny * 2)] == WALL:
                options.append((dx, dy))

        if options:
            dx, dy = random.choice(options)
            wall = idx(cx * 2 + dx, cy * 2 + dy)  # the wall pixel between
            cx, cy = cx + dx, cy + dy
            open_up(grid, wall, idx(cx * 2, cy * 2))
            stack.append((cx, cy))
            yield cx * 2, cy * 2
        else:
            stack.pop()  # dead end: back up
            if stack:
                yield stack[-1][0] * 2, stack[-1][1] * 2


def carve_prim(grid):
    """
    Carve a maze into `grid` using (randomised) Prim's algorithm.

    Keep a list of "frontier" walls: walls between a carved cell and an
    uncarved one. Each step, knock down a random frontier wall, carve the
    cell behind it, and add that cell's walls to the frontier. Because it
    picks from anywhere along the edge of the maze, the maze grows outwards
    in all directions at once, with lots of short dead ends.

    Like carve_backtracker, it yields the spark's (x, y) after each step.
    """
    frontier = []  # entries are (cx, cy, dx, dy): carved cell + direction

    def carve_cell(cx, cy):
        grid[idx(cx * 2, cy * 2)] = OPEN
        for dx, dy in DIRECTIONS:
            nx, ny = cx + dx, cy + dy
            if 0 <= nx < COLS and 0 <= ny < ROWS and grid[idx(nx * 2, ny * 2)] == WALL:
                frontier.append((cx, cy, dx, dy))

    carve_cell(random.randrange(COLS), random.randrange(ROWS))

    while frontier:
        # Take a random frontier wall out of the list. (Swapping it with the
        # last entry first means pop() doesn't have to shuffle the list.)
        i = random.randrange(len(frontier))
        frontier[i], frontier[-1] = frontier[-1], frontier[i]
        cx, cy, dx, dy = frontier.pop()

        nx, ny = cx + dx, cy + dy
        if grid[idx(nx * 2, ny * 2)] != WALL:
            continue  # the cell behind it got carved another way meanwhile

        open_up(grid, idx(cx * 2 + dx, cy * 2 + dy))  # the wall pixel between
        carve_cell(nx, ny)
        yield nx * 2, ny * 2


def carve_wilson(grid):
    """
    Carve a maze into `grid` using Wilson's algorithm.

    Start with one cell in the maze. Then repeatedly pick a cell that isn't
    in the maze yet and go for a random walk from it until the walk bumps
    into the maze. Whenever the walk crosses its own path, the loop it just
    made is erased. When it reaches the maze, the whole walk becomes part of
    the maze. This makes completely unbiased mazes: every possible maze is
    equally likely.

    Cells are (cx, cy) tuples here. The walk is shown with WALKING pixels.
    """
    def cell_px(c):
        return idx(c[0] * 2, c[1] * 2)

    def link_px(a, b):
        # The pixel between two neighbouring cells: halfway between
        # (2*ax, 2*ay) and (2*bx, 2*by), which is (ax+bx, ay+by).
        return idx(a[0] + b[0], a[1] + b[1])

    def in_maze(c):
        return grid[cell_px(c)] == OPEN

    todo = [(cx, cy) for cy in range(ROWS) for cx in range(COLS)]
    first = todo.pop(random.randrange(len(todo)))
    open_up(grid, cell_px(first))
    yield first[0] * 2, first[1] * 2

    while True:
        # Pick a random cell that isn't in the maze yet (or stop if none left).
        start = None
        while todo:
            c = todo.pop(random.randrange(len(todo)))
            if not in_maze(c):
                start = c
                break
        if start is None:
            return

        walk = [start]
        grid[cell_px(start)] = WALKING
        while True:
            here = walk[-1]
            options = []
            for dx, dy in DIRECTIONS:
                nx, ny = here[0] + dx, here[1] + dy
                if 0 <= nx < COLS and 0 <= ny < ROWS:
                    options.append((nx, ny))
            nxt = random.choice(options)

            if in_maze(nxt):
                # Reached the maze: the whole walk becomes passage.
                for a, b in zip(walk, walk[1:] + [nxt]):
                    open_up(grid, cell_px(a), link_px(a, b))
                yield nxt[0] * 2, nxt[1] * 2
                break

            if grid[cell_px(nxt)] == WALKING:
                # Walked into our own path: erase the loop back to that cell.
                while walk[-1] != nxt:
                    gone = walk.pop()
                    grid[cell_px(gone)] = WALL
                    grid[link_px(gone, walk[-1])] = WALL
            else:
                grid[link_px(here, nxt)] = WALKING
                grid[cell_px(nxt)] = WALKING
                walk.append(nxt)
            yield walk[-1][0] * 2, walk[-1][1] * 2


def carve_division(grid):
    """
    Build a maze using "recursive division" - adding walls instead of
    carving passages.

    Start with the whole board open. Split it in two with a wall that has
    one gap in it. Then do the same to each half, and each half of those,
    and so on, until every chamber is only one cell wide or tall.
    The spark draws each wall one pixel at a time.
    """
    # Open everything except the pixels that are always wall (odd x AND odd y).
    for y in range(HEIGHT):
        for x in range(WIDTH):
            if x % 2 == 0 or y % 2 == 0:
                open_up(grid, idx(x, y))
    yield WIDTH // 2, HEIGHT // 2

    def build_wall(x, y):
        p = idx(x, y)
        grid[p] = WALL

    def divide(x0, y0, w, h):
        """Divide the chamber of w x h cells whose top-left cell is (x0, y0)."""
        if w < 2 or h < 2:
            return
        # Cut across the longer side (pick randomly if it's square).
        if w > h or (w == h and random.getrandbits(1)):
            # A vertical wall between cell columns wx and wx + 1.
            wx = x0 + random.randrange(w - 1)
            gap = y0 + random.randrange(h)
            for cy in range(y0, y0 + h):
                if cy != gap:
                    build_wall(wx * 2 + 1, cy * 2)
                    yield wx * 2 + 1, cy * 2
            yield from divide(x0, y0, wx - x0 + 1, h)
            yield from divide(wx + 1, y0, x0 + w - wx - 1, h)
        else:
            # A horizontal wall between cell rows wy and wy + 1.
            wy = y0 + random.randrange(h - 1)
            gap = x0 + random.randrange(w)
            for cx in range(x0, x0 + w):
                if cx != gap:
                    build_wall(cx * 2, wy * 2 + 1)
                    yield cx * 2, wy * 2 + 1
            yield from divide(x0, y0, w, wy - y0 + 1)
            yield from divide(x0, wy + 1, w, y0 + h - wy - 1)

    yield from divide(0, 0, COLS, ROWS)


def carve_hunt_and_kill(grid):
    """
    Carve a maze using "hunt and kill".

    Kill: walk randomly into uncarved cells (like the backtracker) until
    stuck. Hunt: instead of backing up, scan the board column by column for
    an uncarved cell next to the maze, join it on, and start walking again
    from there. The scan shows as a bar sweeping across the board.

    Makes long winding corridors with fewer short dead ends.
    """
    def carved(cx, cy):
        return grid[idx(cx * 2, cy * 2)] == OPEN

    def neighbours(cx, cy, want_carved):
        found = []
        for dx, dy in DIRECTIONS:
            nx, ny = cx + dx, cy + dy
            if 0 <= nx < COLS and 0 <= ny < ROWS and carved(nx, ny) == want_carved:
                found.append((dx, dy))
        return found

    cx, cy = random.randrange(COLS), random.randrange(ROWS)
    open_up(grid, idx(cx * 2, cy * 2))
    yield cx * 2, cy * 2
    scan_from = 0  # every column left of this one is completely carved

    while True:
        # Kill: keep walking into uncarved cells while we can.
        options = neighbours(cx, cy, False)
        if options:
            dx, dy = random.choice(options)
            open_up(grid, idx(cx * 2 + dx, cy * 2 + dy), idx((cx + dx) * 2, (cy + dy) * 2))
            cx, cy = cx + dx, cy + dy
            yield cx * 2, cy * 2
            continue

        # Hunt: sweep across for an uncarved cell that touches the maze.
        found = False
        for hx in range(scan_from, COLS):
            yield [(hx * 2, y) for y in range(HEIGHT)]  # the scanning bar
            column_done = True
            for hy in range(ROWS):
                if carved(hx, hy):
                    continue
                column_done = False
                options = neighbours(hx, hy, True)
                if options:
                    dx, dy = random.choice(options)
                    open_up(grid, idx(hx * 2 + dx, hy * 2 + dy), idx(hx * 2, hy * 2))
                    cx, cy = hx, hy
                    found = True
                    break
            if column_done and hx == scan_from:
                scan_from += 1
            if found:
                break
        if not found:
            return  # nothing left to carve
        yield cx * 2, cy * 2


def carve_eller(grid):
    """
    Carve a maze using Eller's algorithm, one column at a time, left to right.

    Every cell in the current column belongs to a "set" (cells that are
    already joined up somehow). For each column:
      1. Cells that aren't in a set yet get a brand new set of their own.
      2. Randomly join neighbouring cells in the column, but only if they're
         in different sets (joining cells already connected makes a loop).
      3. Carve some passages into the next column, at least one per set,
         so no set gets cut off. The cells they reach join that set.
    In the last column, every neighbouring pair in different sets is joined,
    which connects everything into one maze.

    It only ever needs to remember one column, which is why it's famous for
    being able to make infinitely long mazes.
    """
    JOIN_CHANCE = 0.5          # chance of joining two cells in a column
    EXTRA_RIGHT_CHANCE = 0.3   # chance of extra passages to the next column

    sets = [None] * ROWS
    next_set = 0
    for cx in range(COLS):
        last = cx == COLS - 1

        # 1.
        for cy in range(ROWS):
            if sets[cy] is None:
                sets[cy] = next_set
                next_set += 1
            open_up(grid, idx(cx * 2, cy * 2))
        yield [(cx * 2, y) for y in range(HEIGHT)]  # a bar marking the column

        # 2.
        for cy in range(ROWS - 1):
            if sets[cy] != sets[cy + 1] and (last or random.random() < JOIN_CHANCE):
                open_up(grid, idx(cx * 2, cy * 2 + 1))
                old = sets[cy + 1]
                for i in range(ROWS):   # everything in the old set joins this one
                    if sets[i] == old:
                        sets[i] = sets[cy]
                yield cx * 2, cy * 2 + 1
        if last:
            return

        # 3.
        groups = {}  # set -> list of rows in this column that belong to it
        for cy in range(ROWS):
            groups.setdefault(sets[cy], []).append(cy)
        new_sets = [None] * ROWS
        for s, rows in groups.items():
            must = random.choice(rows)
            for cy in rows:
                if cy == must or random.random() < EXTRA_RIGHT_CHANCE:
                    open_up(grid, idx(cx * 2 + 1, cy * 2))
                    new_sets[cy] = s
                    yield cx * 2 + 1, cy * 2
        sets = new_sets


# ---- The world for the current round ----------------------------------------
# These are made once, in init(), and reused every round. Making new ones
# each round slowly breaks the board's memory into small pieces (it can't
# move things around to close the gaps), until after a few dozen rounds
# there's no gap big enough for a new one and it stops with a MemoryError,
# even with plenty of memory free in total.
grid = None         # WALL or OPEN for every maze pixel (a bytearray)
explorer = None     # the Explorer while a round is on (None between rounds)
revealed_at = None  # when each maze pixel was first seen (ticks_ms), or None
wall_table = None   # the colour of every wall, as r, g, b bytes, including a
                    # border round the maze
exit_p = -1         # the exit pixel, or -1 when exploring everything


class Camera:
    """The explorer's eye: where it is (in blocks) and which way it's looking."""
    def __init__(self):
        self.x = 0.5      # the middle of a pixel is at +0.5
        self.y = 0.5
        self.angle = 0.0  # radians: 0 = east (right), pi/2 = south (down)


cam = Camera()


def reveal(p):
    """Mark maze pixel p as seen, so it shows on the map."""
    if revealed_at[p] is not None:
        return
    now = time.ticks_ms()
    revealed_at[p] = now
    # Pillars (odd x AND odd y) are always wall, so once two of the pixels
    # beside a pillar have been seen, it's obvious the pillar is there too.
    x, y = p % WIDTH, p // WIDTH
    for dx, dy in DIRECTIONS:
        px, py = x + dx, y + dy
        if px % 2 == 1 and py % 2 == 1 and in_maze(px, py) and revealed_at[idx(px, py)] is None:
            seen_beside = 0
            for ex, ey in DIRECTIONS:
                if in_maze(px + ex, py + ey) and revealed_at[idx(px + ex, py + ey)] is not None:
                    seen_beside += 1
            if seen_beside >= 2:
                revealed_at[idx(px, py)] = now


def reveal_around(p):
    """Reveal the 8 pixels around p: the walls beside and behind the explorer."""
    x, y = p % WIDTH, p // WIDTH
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            if in_maze(x + dx, y + dy):
                reveal(idx(x + dx, y + dy))


def make_wall_colours():
    """
    Give every wall a colour. The hue drifts smoothly across the maze, so as
    the explorer walks the colours around it change, and pillars are darker,
    so walls look striped. There's a one-pixel border, because the edge of
    the maze is a wall too.
    """
    base = random.random()
    phase_x = random.random() * 6.3
    phase_y = random.random() * 6.3
    i = 0
    for y in range(-1, HEIGHT + 1):
        for x in range(-1, WIDTH + 1):
            hue = (base + WALL_HUE_SPREAD[0] * math.sin(x * 0.29 + phase_x)
                   + WALL_HUE_SPREAD[1] * math.sin(y * 0.8 + x * 0.11 + phase_y))
            pillar = x % 2 == 1 and y % 2 == 1
            s, v = PILLAR_SV if pillar else PANEL_SV
            wall_table[i], wall_table[i + 1], wall_table[i + 2] = hsv_to_rgb(hue, s, v)
            i += 3


def wall_colour(x, y):
    i = ((y + 1) * (WIDTH + 2) + (x + 1)) * 3
    return wall_table[i], wall_table[i + 1], wall_table[i + 2]


def is_exit_door(x, y):
    """The exit is a glowing block just outside the maze, next to the exit pixel."""
    return exit_p >= 0 and x == WIDTH and y == exit_p // WIDTH


def door_pulse():
    return 0.75 + 0.25 * math.sin(time.ticks_ms() / 180)


def solid(x, y):
    """True for walls, including everything outside the maze."""
    return not in_maze(x, y) or grid[idx(x, y)] == WALL


# ---- The explorer -------------------------------------------------------------
class Explorer:
    """
    Explores depth-first like the racers in maze_explorer.py, but it has a
    heading, so it has to turn to face where it's going, and it walks back
    the way it came out of dead ends. It also uses what it has SEEN: it
    heads for the exit once it can see it, and skips dead ends it can see.

    `path` is the list of pixels from the start to where it is now.

    There's only ever one Explorer: begin() wipes its memory for a new round
    (see "The world for the current round" for why it isn't remade).
    """

    def __init__(self):
        n = WIDTH * HEIGHT
        self.order = [0] * n            # 0 = not visited, else 1, 2, 3... in visit order
        self.on_path = bytearray(n)     # 1 = on the way back to the start
        self.ruled_out = [None] * n     # when it spotted this was a dead end
        self.path = []

    def begin(self, start, heading):
        """Forget everything, and start a new round at pixel `start`."""
        for i in range(WIDTH * HEIGHT):
            self.order[i] = 0
            self.on_path[i] = 0
            self.ruled_out[i] = None
        del self.path[:]
        self.visits = 0
        self.heading = heading          # an index into HEADINGS
        self.shown = start              # where the map shows it (it moves halfway through a step)
        self.enter(start)

    def here(self):
        return self.path[-1]

    def enter(self, p):
        self.visits += 1
        self.order[p] = self.visits
        self.on_path[p] = 1
        self.path.append(p)

    def exit_in_sight(self, p, heading):
        """
        True if, looking along `heading` from pixel p, there's a straight run
        of passage to the exit, and the explorer has already seen the exit.
        """
        if exit_p < 0 or revealed_at[exit_p] is None:
            return False
        x, y = p % WIDTH, p // WIDTH
        dx, dy = HEADINGS[heading]
        while True:
            x, y = x + dx, y + dy
            if solid(x, y):
                return False
            if idx(x, y) == exit_p:
                return True

    def seen_dead_end(self, p, heading):
        """
        Looking along `heading` from pixel p: has the explorer already seen
        that this passage is a straight dead end? That means every pixel of
        it, the walls on both sides and the wall at the end have been seen,
        there are no side openings, and it isn't the exit. If so, returns the
        passage's pixels; otherwise (including "can't tell yet") None.
        """
        x, y = p % WIDTH, p // WIDTH
        dx, dy = HEADINGS[heading]
        sx, sy = -dy, dx  # one step sideways

        def unseen(x, y):
            return in_maze(x, y) and revealed_at[idx(x, y)] is None

        passage = []
        while True:
            x, y = x + dx, y + dy
            if unseen(x, y):
                return None                       # can't see that far
            if solid(x, y):
                return passage if passage else None  # the wall at the end
            q = idx(x, y)
            if q == exit_p or self.order[q]:
                return None
            for side in (1, -1):
                ax, ay = x + sx * side, y + sy * side
                if unseen(ax, ay) or not solid(ax, ay):
                    return None                   # unknown, or an opening
            passage.append(q)

    def rule_out(self, passage):
        """Cross a dead end off, so it flashes on the map and is never walked."""
        now = time.ticks_ms()
        for q in passage:
            if self.ruled_out[q] is None:
                self.ruled_out[q] = now

    def next_move(self):
        """
        Decide where to go next: (heading, pixel, going_back), or None when
        there's nowhere left (it has explored everything and is back at the
        start).
        """
        here = self.here()
        x, y = here % WIDTH, here // WIDTH
        choices = []
        for heading, (dx, dy) in enumerate(HEADINGS):
            nx, ny = x + dx, y + dy
            if solid(nx, ny):
                continue
            n = idx(nx, ny)
            if self.order[n] or self.ruled_out[n] is not None:
                continue  # been there, or a known dead end
            dead_end = self.seen_dead_end(here, heading)
            if dead_end:
                self.rule_out(dead_end)
                continue
            choices.append((heading, n, False))

        if choices:
            for c in choices:
                if self.exit_in_sight(here, c[0]):
                    return c
            for c in choices:
                if c[0] == self.heading and random.random() < STRAIGHT_BIAS:
                    return c
            return random.choice(choices)

        if len(self.path) == 1:
            return None
        # Dead end: go back one pixel.
        prev = self.path[-2]
        for heading, (dx, dy) in enumerate(HEADINGS):
            if in_maze(x + dx, y + dy) and idx(x + dx, y + dy) == prev:
                return (heading, prev, True)


# ---- The first-person view ------------------------------------------------------
def fog_at(dist):
    """How bright something `dist` blocks away is: 1 close up, 0 at SIGHT_DISTANCE."""
    t = (SIGHT_DISTANCE + 0.5 - dist) / SIGHT_DISTANCE
    if t <= 0:
        return 0.0
    return min(1.0, t) ** FOG_CURVE


@micropython.native
def cast_ray(px, py, rx, ry):
    """
    Shoot one ray from (px, py) in direction (rx, ry) until it hits a wall.
    Returns (distance, (r, g, b)) of the wall it hits.

    This is the standard grid-stepping ("DDA") method: work out how far
    along the ray the next vertical and the next horizontal grid line are,
    and always step to whichever is nearer. Every pixel the ray crosses
    within SIGHT_DISTANCE is revealed on the map.

    Two kinds of distance are used. The ray's steps measure distance
    straight ahead of the camera, which is right for how tall to draw a
    wall (otherwise walls bulge, like a fish-eye lens). But for how far the
    explorer can SEE, it's the real distance along the ray that matters, or
    things off to the side would count as closer than they are. The real
    distance is the straight-ahead one times `ray_length`.
    """
    mx, my = int(px), int(py)  # the pixel we're in
    ray_length = math.sqrt(rx * rx + ry * ry)
    exit_row = exit_p // WIDTH if exit_p >= 0 else -1
    delta_x = abs(1 / rx) if rx else 1e30  # ray length for one whole step in x
    delta_y = abs(1 / ry) if ry else 1e30
    if rx < 0:
        step_x, side_x = -1, (px - mx) * delta_x  # distance to the next x line
    else:
        step_x, side_x = 1, (mx + 1 - px) * delta_x
    if ry < 0:
        step_y, side_y = -1, (py - my) * delta_y
    else:
        step_y, side_y = 1, (my + 1 - py) * delta_y

    while True:
        entering = side_x if side_x < side_y else side_y  # how far ahead the next pixel starts
        seen_from = entering * ray_length                  # ...and how far away that really is
        if seen_from > SIGHT_DISTANCE + 0.5 and (my != exit_row or rx <= 0):
            # Too far to see anything. (Only the exit light could still be
            # seen, at the end of the exit's row, and only looking right.)
            return entering, (0, 0, 0)
        if side_x < side_y:
            side_x += delta_x
            mx += step_x
            side = 0
        else:
            side_y += delta_y
            my += step_y
            side = 1
        inside = 0 <= mx < WIDTH and 0 <= my < HEIGHT
        if inside and seen_from <= SIGHT_DISTANCE and revealed_at[my * WIDTH + mx] is None:
            reveal(my * WIDTH + mx)
        if not inside or grid[my * WIDTH + mx] == WALL:
            break

    # Distance measured straight ahead (not along the ray), so walls don't bulge.
    dist = max(0.05, side_x - delta_x if side == 0 else side_y - delta_y)
    if is_exit_door(mx, my):
        # The exit is a light, so it can be seen from any distance, and
        # seeing it tells the explorer where the exit is.
        reveal(exit_p)
        return dist, scaled(DOOR_RGB, door_pulse())
    shade = fog_at(dist * ray_length) * (SIDE_SHADE if side == 1 else 1)
    return dist, scaled(wall_colour(mx, my), shade)


@micropython.native
def floor_trail(rx, ry, dist):
    """
    The trail colour of the maze pixel the explorer sees on the floor `dist`
    blocks ahead along a ray, or None if it hasn't walked there.
    """
    fx = math.floor(cam.x + rx * dist)
    fy = math.floor(cam.y + ry * dist)
    if not in_maze(fx, fy):
        return None
    p = fy * WIDTH + fx
    n = explorer.order[p]
    if not n:
        return None
    real_dist = dist * math.sqrt(rx * rx + ry * ry)  # `dist` is straight ahead; see cast_ray()
    level = (1 if explorer.on_path[p] else DEAD_END_LEVEL) * FLOOR_TRAIL_LEVEL * fog_at(real_dist)
    return scaled(RAINBOW[n % RAINBOW_COLOURS], level)


def view_pen(red, green, blue, fade, white):
    """A pen for a view colour, washed out to white by `white`, then dimmed by `fade`."""
    if white:
        red += (255 - red) * white
        green += (255 - green) * white
        blue += (255 - blue) * white
    return graphics.create_pen(int(red * fade), int(green * fade), int(blue * fade))


@micropython.native
def draw_view(fade=1.0, white=0.0):
    """
    Draw the first-person view. `fade` dims it (0 = black), `white` washes it out.

    Working out colours one LED at a time is slow in Python, so as much as
    possible is drawn with rectangles (which the board draws very fast):
      1. the ceiling and floor, a row at a time, for the whole view;
      2. for each column, the part where every ray hits wall, in one go;
      3. then only the LEDs left over - the soft top and bottom edges of
         walls, and any trail on the floor - one at a time.
    """
    scale = VIEW_H * WALL_SCALE     # how tall a wall at distance 1 is, in LEDs
    plane = (VIEW_W / 2) / scale    # how wide the view is (this keeps blocks square)
    dir_x, dir_y = math.cos(cam.angle), math.sin(cam.angle)
    plane_x, plane_y = -dir_y * plane, dir_x * plane  # points to the right of the view
    horizon = VIEW_H / 2

    # 1. A black ceiling, and a floor that gets lighter towards the bottom.
    for r in range(VIEW_H):
        back = BACKGROUND[r]
        graphics.set_pen(view_pen(back[0], back[1], back[2], fade, white))
        fill(0, r, VIEW_W, 1)

    for col in range(VIEW_W):
        # Shoot this column's rays. For each, remember where its wall's top
        # and bottom edges are on the LEDs, and the wall's colour.
        walls = []
        red = green = blue = 0
        highest_top = shortest_top = VIEW_H       # the tallest and shortest walls' tops...
        lowest_bottom = shortest_bottom = 0.0     # ...and bottoms
        for s in range(SUBRAYS):
            cam_x = 2 * (col + (s + 0.5) / SUBRAYS) / VIEW_W - 1  # -1 = left edge, +1 = right
            dist, wall = cast_ray(cam.x, cam.y, dir_x + plane_x * cam_x, dir_y + plane_y * cam_x)
            half = scale / dist / 2
            top, bottom = horizon - half, horizon + half
            walls.append((top, bottom, wall))
            highest_top = min(highest_top, top)
            shortest_top = max(shortest_top, top) if s else top
            lowest_bottom = max(lowest_bottom, bottom)
            shortest_bottom = min(shortest_bottom, bottom) if s else bottom
            red += wall[0]
            green += wall[1]
            blue += wall[2]

        # 2. The LEDs every ray sees as wall: one rectangle, in their average colour.
        solid_from = max(0, math.ceil(shortest_top))
        solid_to = min(VIEW_H, math.floor(shortest_bottom))
        if solid_to > solid_from:
            graphics.set_pen(view_pen(red / SUBRAYS, green / SUBRAYS, blue / SUBRAYS, fade, white))
            fill(col, solid_from, 1, solid_to - solid_from)

        # 3. The rest of the column: wall edges, and trail on the floor.
        cam_x = 2 * (col + 0.5) / VIEW_W - 1       # the ray through the middle of the column
        rx, ry = dir_x + plane_x * cam_x, dir_y + plane_y * cam_x
        for r in range(VIEW_H):
            if solid_from <= r < solid_to:
                continue  # done already
            back = None
            # Is there trail on the floor here (where no wall hides it)? The eye
            # is half a block up, so an LED this far below the horizon shows
            # the floor this far ahead.
            below = r + 0.5 - horizon
            if below > 0 and r + 1 > shortest_bottom and FLOOR_TRAIL_LEVEL > 0:
                back = floor_trail(rx, ry, scale * 0.5 / below)
            touches_wall = r + 1 > highest_top and r < lowest_bottom
            if back is None:
                if not touches_wall:
                    continue  # plain ceiling or floor, drawn already
                back = BACKGROUND[r]

            # Add up what each ray sees at this LED. Where a wall's edge
            # crosses it, blend wall and background by how much each covers.
            red = green = blue = 0
            for top, bottom, wall in walls:
                cover = min(r + 1, bottom) - max(r, top)  # how much is wall, 0 to 1
                if cover >= 1:
                    red += wall[0]
                    green += wall[1]
                    blue += wall[2]
                elif cover <= 0:
                    red += back[0]
                    green += back[1]
                    blue += back[2]
                else:
                    keep = 1 - cover
                    red += back[0] * keep + wall[0] * cover
                    green += back[1] * keep + wall[1] * cover
                    blue += back[2] * keep + wall[2] * cover
            graphics.set_pen(view_pen(red / SUBRAYS, green / SUBRAYS, blue / SUBRAYS, fade, white))
            put(col, r)


# ---- The map -------------------------------------------------------------------
def draw_map(shift=0, dead_end_level=DEAD_END_LEVEL):
    """
    Draw the map. `shift` moves the rainbow along the trail (for the
    celebration) and `dead_end_level` is how bright trail it has backed out of is.
    """
    # The column between the view and the map is a wall, so the maze is closed
    # off from the view. (The map's other three sides are the board's edges.)
    graphics.set_pen(MAP_WALL_PEN)
    fill(VIEW_W, 0, 1, BOARD_H)

    now = time.ticks_ms()
    for p in range(WIDTH * HEIGHT):
        seen = revealed_at[p]
        if seen is None:
            continue
        age = time.ticks_diff(now, seen)
        if age <= 0:
            continue  # not revealed yet (the reveal wave at the end of a round)
        f = age / REVEAL_FADE_MS  # newly seen pixels fade in
        if grid[p] == WALL:
            pen = MAP_WALL_PEN if f >= 1 else rgb_pen(scaled(MAP_WALL_RGB, f))
        elif explorer.order[p]:
            colour = (explorer.order[p] - shift) % RAINBOW_COLOURS
            level = 1 if explorer.on_path[p] else dead_end_level
            if f >= 1 and level == 1:
                pen = RAINBOW_PENS[colour]
            elif f >= 1 and level == DEAD_END_LEVEL:
                pen = DEAD_END_PENS[colour]
            else:
                pen = rgb_pen(scaled(RAINBOW[colour], level * min(f, 1)))
        elif explorer.ruled_out[p] is not None:
            # A dead end it spotted: a quick flash fading back to black.
            t = ms_since(explorer.ruled_out[p]) / RULED_OUT_FLASH_MS
            if t >= 1:
                continue
            pen = rgb_pen(scaled(RULED_OUT_FLASH_RGB, (1 - t) * min(f, 1)))
        else:
            continue  # seen but not walked: left black ("hollow")
        graphics.set_pen(pen)
        put(MAP_X + p % WIDTH, p // WIDTH)

    # The exit pulses once it's been seen.
    if exit_p >= 0 and revealed_at[exit_p] is not None and not explorer.order[exit_p]:
        graphics.set_pen(rgb_pen(scaled((255, 255, 255), door_pulse())))
        put(MAP_X + exit_p % WIDTH, exit_p // WIDTH)

    graphics.set_pen(WHITE)
    put(MAP_X + explorer.shown % WIDTH, explorer.shown // WIDTH)


def render(fade=1.0, white=0.0, shift=0, dead_end_level=DEAD_END_LEVEL):
    """Draw a whole frame into the graphics buffer (doesn't touch the LEDs)."""
    graphics.set_pen(BLACK)
    graphics.clear()
    draw_label()
    if explorer is None:
        return
    if fade > 0:  # (when it's faded right out there's nothing to draw)
        draw_view(fade, white)
    draw_map(shift, dead_end_level)


# ---- Timing and animation ---------------------------------------------------------
# Each `yield` is one frame handed back to whoever is calling draw(), so the
# launcher keeps updating the LEDs and checking buttons while we animate.
def animate(ms, draw_frame):
    """Call draw_frame(t) once a frame, with t going from 0.0 to 1.0 over `ms`."""
    start = time.ticks_ms()
    while True:
        t = clamp01(ms_since(start) / ms)
        draw_frame(t)
        if t >= 1:
            return
        yield


def turn(quarters):
    """Turn by a number of quarter turns: +1 right, -1 left, +2 or -2 all the way round."""
    start_angle = cam.angle
    end_angle = start_angle + quarters * math.pi / 2
    ms = TURN_AROUND_MS if abs(quarters) == 2 else TURN_MS

    def frame(t):
        cam.angle = start_angle + (end_angle - start_angle) * smooth(t)
        render()

    yield from animate(ms, frame)
    explorer.heading = (explorer.heading + quarters) % 4
    cam.angle = explorer.heading * math.pi / 2  # tidy up any rounding


def turn_to_face(heading):
    quarters = (heading - explorer.heading) % 4  # 1 = right, 2 = round, 3 = left
    if quarters == 1:
        yield from turn(1)
    elif quarters == 3:
        yield from turn(-1)
    elif quarters == 2:
        yield from turn(2 if random.random() < 0.5 else -2)


def walk_to(p, speedup=1.0):
    """
    Walk to the neighbouring pixel p. Steady speed (no easing), so a run of
    steps down a long corridor is one smooth glide.
    """
    from_x, from_y = cam.x, cam.y
    to_x, to_y = p % WIDTH + 0.5, p // WIDTH + 0.5

    def frame(t):
        cam.x = from_x + (to_x - from_x) * t
        cam.y = from_y + (to_y - from_y) * t
        if t >= 0.5:
            explorer.shown = p
        render()

    yield from animate(MOVE_MS / speedup, frame)
    reveal_around(p)


def hold(ms):
    """Keep drawing frames (nothing moving) for `ms`."""
    yield from animate(ms, lambda t: render())


# ---- The whole show, as one long generator ----------------------------------------
GENERATORS = {
    "backtracker": carve_backtracker,
    "prim": carve_prim,
    "wilson": carve_wilson,
    "division": carve_division,
    "hunt": carve_hunt_and_kill,
    "eller": carve_eller,
}

LABELS = {
    "backtracker": "BACKTRACKER",
    "prim": "PRIM",
    "wilson": "WILSON",
    "division": "DIVISION",
    "hunt": "HUNT-KILL",
    "eller": "ELLER",
}


def play_forever():
    global grid, explorer, revealed_at, exit_p
    round_number = 0
    while True:
        explorer = None
        style = MAZE_STYLE
        if style == "cycle":
            style = MAZE_CYCLE[round_number % len(MAZE_CYCLE)]
        elif style == "random":
            style = random.choice(MAZE_CYCLE)
        round_number += 1

        # The algorithm's name on its own for a moment.
        show_label(LABELS[style])
        while label is not None:
            render()
            yield

        # Tidy up memory left over from the last round (a good moment for
        # the pause this takes, as the screen is dark).
        gc.collect()

        # Carve the maze all at once: it's hidden, so there's nothing to watch.
        for i in range(WIDTH * HEIGHT):
            grid[i] = WALL
            revealed_at[i] = None
        for _ in GENERATORS[style](grid):
            pass
        make_wall_colours()

        # Start on the left edge facing into the maze; the exit is on the right.
        find_exit = GOAL == "exit"
        start = idx(0, random.randrange(ROWS) * 2)
        exit_p = idx(WIDTH - 1, random.randrange(ROWS) * 2) if find_exit else -1
        THE_EXPLORER.begin(start, 0)
        explorer = THE_EXPLORER
        cam.x, cam.y, cam.angle = 0.5, start // WIDTH + 0.5, 0.0
        reveal_around(start)

        yield from animate(FADE_IN_MS, lambda t: render(fade=t))

        # Explore.
        found_exit = False
        while True:
            move = explorer.next_move()
            if move is None:
                break  # explored everything and back at the start
            heading, p, going_back = move

            if going_back and (heading - explorer.heading) % 4 == 2:
                yield from hold(DEAD_END_PAUSE_MS)  # a moment to take in the dead end
            yield from turn_to_face(heading)

            # Look before stepping: having turned, it can now see down the
            # passage. If that shows it's a dead end, cross it off and choose again.
            if not going_back:
                dead_end = explorer.seen_dead_end(explorer.here(), heading)
                if dead_end:
                    explorer.rule_out(dead_end)
                    yield from hold(SPOTTED_PAUSE_MS)
                    continue

            yield from walk_to(p, BACKTRACK_SPEEDUP if going_back else 1)
            if going_back:
                explorer.on_path[explorer.path.pop()] = 0
            else:
                explorer.enter(p)
            if p == exit_p:
                found_exit = True
                break

        # ---- Celebration ----
        if found_exit:
            # Face the glowing door and walk into the light.
            yield from turn_to_face(0)
            start_x = cam.x

            def into_the_light(t):
                cam.x = start_x + 0.42 * t
                render(white=t * t)

            yield from animate(EXIT_WALK_MS, into_the_light)

        # Reveal the rest of the map in a wave spreading out from the explorer.
        now = time.ticks_ms()
        ex, ey = explorer.here() % WIDTH, explorer.here() // WIDTH
        for p in range(WIDTH * HEIGHT):
            if revealed_at[p] is None:
                d = max(abs(p % WIDTH - ex), abs(p // WIDTH - ey))
                revealed_at[p] = time.ticks_add(now, d * REVEAL_WAVE_MS)

        # The view fades out while the rainbow flows along the trail. When it
        # found the exit, the dead ends fade away, leaving the route it took.
        def celebrate(t):
            shift = ms_since(now) // 30
            if found_exit:
                dead_ends = DEAD_END_LEVEL * (1 - 0.75 * clamp01(t * 2))
                render(fade=1 - clamp01(t * 3), white=1.0, shift=shift, dead_end_level=dead_ends)
            else:
                render(fade=1 - clamp01(t * 3), shift=shift, dead_end_level=1.0)

        yield from animate(CELEBRATE_MS, celebrate)

        # Wipe left to right with a white bar, leaving darkness behind.
        def wipe(t):
            x = int(t * BOARD_W)  # where the bar is
            render(fade=0.0, shift=ms_since(now) // 30,
                   dead_end_level=DEAD_END_LEVEL * 0.25 if found_exit else 1.0)
            graphics.set_pen(BLACK)
            if x > 0:
                fill(0, 0, x, BOARD_H)
            if x < BOARD_W:
                graphics.set_pen(WHITE)
                fill(x, 0, 1, BOARD_H)

        yield from animate(WIPE_MS, wipe)


# ---- The two functions the launcher calls -------------------------------------
def init():
    # Pens (colours ready to draw with) need `graphics`, which only exists
    # once the launcher has set it, so they're created here, not at the top.
    global BLACK, WHITE, MAP_WALL_PEN, RAINBOW, RAINBOW_PENS, DEAD_END_PENS, BACKGROUND, frames

    # The world's memory, made once and reused every round.
    global grid, revealed_at, wall_table, THE_EXPLORER
    grid = bytearray(WIDTH * HEIGHT)
    revealed_at = [None] * (WIDTH * HEIGHT)
    wall_table = bytearray((WIDTH + 2) * (HEIGHT + 2) * 3)
    THE_EXPLORER = Explorer()

    BLACK = graphics.create_pen(0, 0, 0)
    WHITE = graphics.create_pen(255, 255, 255)
    MAP_WALL_PEN = rgb_pen(MAP_WALL_RGB)
    RAINBOW = [hsv_to_rgb(i / RAINBOW_COLOURS, 1.0, 1.0) for i in range(RAINBOW_COLOURS)]
    RAINBOW_PENS = [rgb_pen(c) for c in RAINBOW]
    DEAD_END_PENS = [rgb_pen(scaled(c, DEAD_END_LEVEL)) for c in RAINBOW]

    # The view's background for each row: a black ceiling, and a floor that
    # gets lighter towards the bottom (nearer the explorer).
    BACKGROUND = []
    for r in range(VIEW_H):
        below = (r + 0.5 - VIEW_H / 2) / (VIEW_H / 2)
        BACKGROUND.append(scaled(FLOOR_RGB, below * below) if below > 0 else (0, 0, 0))

    # The VOL buttons, read directly: each is wired to a GPIO pin that reads
    # 0 while the button is held down (PULL_UP keeps it at 1 otherwise).
    global flip_pins, upside_down
    flip_pins = [Pin(n, Pin.IN, Pin.PULL_UP) for n in FLIP_BUTTONS]
    upside_down = load_upside_down()

    frames = play_forever()


def draw():
    check_flip_button()
    try:
        if SHOW_FRAME_TIME:
            started = time.ticks_us()
            next(frames)
            print("frame took", time.ticks_diff(time.ticks_us(), started) // 1000, "ms")
        else:
            next(frames)  # run the show until its next `yield`, i.e. one frame
    except BaseException as e:
        # Something stopped the show. Write down what, in ERROR_FILE, so it
        # can be read later even if nobody was watching, then stop as usual.
        # (BaseException also catches KeyboardInterrupt: a Ctrl-C sent over
        # USB, for example by a program on the computer connecting to the board.)
        try:
            with open(ERROR_FILE, "w") as f:
                if isinstance(e, KeyboardInterrupt):
                    f.write("stopped by Ctrl-C over USB (a computer connected to the board)\n")
                f.write("free memory: " + str(gc.mem_free()) + "\n")
                sys.print_exception(e, f)
        except OSError:
            pass
        raise


# ---- Running this file directly (not via the launcher) ----------------------------
if __name__ == "__main__":
    from picographics import PicoGraphics, DISPLAY_GALACTIC_UNICORN

    gu = GalacticUnicorn()
    graphics = PicoGraphics(display=DISPLAY_GALACTIC_UNICORN)
    init()

    while True:
        draw()
        if gu.is_pressed(GalacticUnicorn.SWITCH_BRIGHTNESS_UP):
            gu.adjust_brightness(+0.01)
        if gu.is_pressed(GalacticUnicorn.SWITCH_BRIGHTNESS_DOWN):
            gu.adjust_brightness(-0.01)
        gu.update(graphics)
        time.sleep(0.001)
