"""
Maze race for the Pimoroni Galactic Unicorn (53 x 11 LEDs).

1. A random maze is carved out. A white spark dashes around doing the
   carving; fresh passages flash and then settle to dim (unexplored).
2. Two explorers race in opposite directions:
     * WARM (reds/oranges/yellows) starts on the left, heads for the right.
     * COOL (cyans/blues/purples) starts on the right, heads for the left.
   Each goal pulses in its explorer's colour. Visited pixels become brighter,
   and each explorer's path from its start is drawn as a colour trail.
   When an explorer backs out of a dead end, the trail it leaves behind
   cools down like embers.
3. The first to reach its goal wins: its trail flows, the display is wiped,
   and a new maze is generated.

Layout trick: the area beyond the edge of the display acts as wall. "Cells"
live on EVEN pixel coordinates, and the ODD pixels between them are either
wall or an opened passage:

    x: 0 1 2 3 4 ...            C = cell (always open)
       C ? C ? C ...            ? = wall or passage between two cells
       ? # ? # ? ...            # = always wall
       C ? C ? C ...

Because 53 and 11 are odd, cells land exactly on both edges:
53 pixels -> 27 cells across, 11 pixels -> 6 cells down.

The maze is "perfect" (exactly one route between any two points), so the
two explorers' routes often share corridors. They're independent "ghosts":
each only remembers where IT has been, and they pass through each other.
Where both trails cover a pixel, whoever passed through most recently is
drawn on top.

This file works two ways:
  * As an effect for the board's standard main.py launcher, which sets
    `graphics`, calls init() once, then calls draw() once per frame.
  * Run directly (e.g. "Run current file" in MicroPico), using the code at
    the bottom of the file.
"""

import time
import math
import random
from machine import Pin
from galactic import GalacticUnicorn

graphics = None  # the launcher (or the bottom of this file) fills this in

WIDTH = GalacticUnicorn.WIDTH    # 53
HEIGHT = GalacticUnicorn.HEIGHT  # 11
COLS = (WIDTH + 1) // 2          # 27 maze cells across
ROWS = (HEIGHT + 1) // 2         # 6 maze cells down

# ---- Settings you can tweak -------------------------------------------------
GENERATE_DELAY = 0.005   # seconds between carving steps
STEP_DELAY = 0.05        # seconds between explorer steps
CELEBRATE_SECONDS = 3.5  # how long the winner's trail flows
WIPE_DELAY = 0.02        # seconds per column of the wipe
TRAIL_LENGTH = 60        # pixels of path before a trail's colours repeat

CARVE_FLASH_MS = 400     # how long freshly carved passages glow
EMBER_MS = 1500          # how long abandoned trail takes to cool down

SPOTLIGHT_MS = 450       # how long each "closing square" takes
SPOTLIGHT_RADIUS = 8     # how big the square starts

WAVE_SPEED = 40          # victory wave speed, in pixels per second
WAVE_FADE_MS = 400       # how long each pixel of the wave glows

OPEN_RGB = (25, 25, 60)          # unexplored passage (dim blue)
VISITED_RGB = (150, 150, 170)    # explored passage (brighter)
CARVE_FLASH_RGB = (110, 110, 220)
WALKING_RGB = (70, 30, 90)       # Wilson's algorithm's wandering walk
BLACK_RGB = (0, 0, 0)
STATE_RGB = (BLACK_RGB, OPEN_RGB, VISITED_RGB, WALKING_RGB)  # by pixel state

# Which maze generator to use: "backtracker", "prim", "wilson", "division",
# "hunt", "eller", or "cycle" (take turns, in the order of MAZE_CYCLE) or
# "random".
MAZE_STYLE = "cycle"
MAZE_CYCLE = ("backtracker", "prim", "wilson", "division", "hunt", "eller")

LABEL_HOLD_MS = 1200     # the algorithm's name shows alone this long...
LABEL_FADE_MS = 800      # ...then fades out this long while the maze is drawn
LABEL_BRIGHTNESS = 200   # 0-255
LABEL_UPSIDE_DOWN = True  # True if the board is mounted rotated 180 degrees,
                          # so the name still reads the right way up. This is
                          # only the starting value: either VOL button flips
                          # it, and the choice is remembered in SETTINGS_FILE.
FLIP_BUTTONS = (GalacticUnicorn.SWITCH_VOLUME_UP, GalacticUnicorn.SWITCH_VOLUME_DOWN)
SETTINGS_FILE = "maze_settings.txt"

# Generators that take many small steps can show several steps per frame,
# so they don't take too long. (Wilson's random walks take 700-2000 steps.)
STEPS_PER_FRAME = {"wilson": 4}

WARM_HUES = (0.0, 0.14)   # red -> orange -> yellow
COOL_HUES = (0.48, 0.80)  # cyan -> blue -> purple

# ---- What each pixel can be ------------------------------------------------
# The whole maze is one bytearray with one byte per LED (index = y*WIDTH + x).
WALL = 0       # nothing there
OPEN = 1       # passage nobody has visited yet (dim)
VISITED = 2    # passage at least one explorer has visited (brighter)
WALKING = 3    # only while generating: Wilson's algorithm's trial walk

# (dx, dy) for right, left, down, up
DIRECTIONS = ((1, 0), (-1, 0), (0, 1), (0, -1))


def hsv_to_rgb(h, s, v):
    """Convert hue/saturation/value (each 0.0-1.0) to an (r, g, b) tuple of 0-255."""
    i = int(h * 6) % 6
    f = h * 6 - int(h * 6)
    p = v * (1 - s)
    q = v * (1 - f * s)
    t = v * (1 - (1 - f) * s)
    r, g, b = ((v, t, p), (q, v, p), (p, v, t), (p, q, v), (t, p, v), (v, p, q))[i]
    return int(r * 255), int(g * 255), int(b * 255)


def trail_colours(hues):
    """
    A list of TRAIL_LENGTH colours that sweep from one hue to the other and
    back again (0 -> 1 -> 0), so the colours repeat smoothly with no jump.
    """
    low, high = hues
    colours = []
    for i in range(TRAIL_LENGTH):
        there_and_back = 1 - abs(2 * i / TRAIL_LENGTH - 1)
        colours.append(hsv_to_rgb(low + (high - low) * there_and_back, 1.0, 1.0))
    return colours


def idx(x, y):
    """Turn an (x, y) pixel position into an index into the maze bytearray."""
    return y * WIDTH + x


def two_different_rows():
    """Two different cell rows, as pixel y coordinates (cells are on even pixels)."""
    a = random.randrange(ROWS)
    b = random.randrange(ROWS - 1)
    if b >= a:
        b += 1
    return a * 2, b * 2


# ---- A tiny hand-made font --------------------------------------------------
# Each letter is 5 rows of "#" (lit) and "." (unlit). Most are 3 pixels
# wide; M, N and W need a little more room. Only the letters the maze names
# use are here - add more the same way. Unknown characters show as a gap.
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


def draw_text(text, x, y, pen, upside_down=False):
    """
    Draw text with its top-left at (x, y). If upside_down, everything is
    rotated 180 degrees around the middle of the display, so (0, 0) ends up
    in the bottom-right corner and the text reads correctly on a board
    that's mounted upside down.
    """
    graphics.set_pen(pen)
    for ch in text:
        rows = glyph(ch)
        for row, bits in enumerate(rows):
            for col, bit in enumerate(bits):
                if bit == "#":
                    px, py = x + col, y + row
                    if upside_down:
                        px, py = WIDTH - 1 - px, HEIGHT - 1 - py
                    graphics.pixel(px, py)
        x += len(rows[0]) + 1


# The algorithm name in the corner: (text, time it starts fading, on_top),
# or None when nothing is showing.
label = None
last_label_text = ""
upside_down = LABEL_UPSIDE_DOWN  # replaced by the saved setting in init()


def show_label(text, on_top=False):
    global label, last_label_text
    label = (text, time.ticks_add(time.ticks_ms(), LABEL_HOLD_MS), on_top)
    last_label_text = text


def draw_label(on_top):
    """
    Draw the name, if it's showing on this layer. render() calls this twice:
    first underneath everything (the usual start-of-round name, so passages
    carved over the letters cover them up while the rest keeps fading), and
    last on top of everything (when the flip button shows the new way up).
    """
    global label
    if label is None or label[2] != on_top:
        return
    text, fade_start, _ = label
    fading_for = time.ticks_diff(time.ticks_ms(), fade_start)  # negative = not yet
    if fading_for >= LABEL_FADE_MS:
        label = None
        return
    if on_top:
        # A black backing so the words stay readable on top of the maze.
        w, h = text_width(text) + 1, FONT_HEIGHT + 1
        graphics.set_pen(BLACK)
        if upside_down:
            graphics.rectangle(WIDTH - w, HEIGHT - h, w, h)
        else:
            graphics.rectangle(0, 0, w, h)
    brightness = 1 - max(0, fading_for) / LABEL_FADE_MS   # 1.0 down to 0.0
    level = int(LABEL_BRIGHTNESS * brightness)
    draw_text(text, 0, 0, graphics.create_pen(level, level, level), upside_down)


# ---- The flip button --------------------------------------------------------
def load_upside_down():
    try:
        with open(SETTINGS_FILE) as f:
            return f.read().strip() == "upside down"
    except OSError:  # no settings saved yet
        return LABEL_UPSIDE_DOWN


def save_upside_down():
    try:
        with open(SETTINGS_FILE, "w") as f:
            f.write("upside down" if upside_down else "upright")
    except OSError:
        pass  # not being able to save isn't worth crashing over


flip_was_pressed = False


def check_flip_button():
    """Either VOL button flips which way up the text is drawn."""
    global upside_down, flip_was_pressed
    pressed = any(pin.value() == 0 for pin in flip_pins)  # 0 = pressed
    if pressed and not flip_was_pressed:  # only when it's first pressed down
        upside_down = not upside_down
        save_upside_down()
        show_label(last_label_text, on_top=True)  # show the new way up
    flip_was_pressed = pressed


# ---- Fading pixels ("embers") -----------------------------------------------
# A dictionary from pixel index -> (start colour, end colour, start time, ms).
# Each frame these are drawn on top of the maze, part-way between the two
# colours. Once finished they're removed, and the normal maze colour (which
# matches the end colour) shows instead.
embers = {}


def add_ember(p, from_rgb, to_rgb, duration_ms):
    embers[p] = (from_rgb, to_rgb, time.ticks_ms(), duration_ms)


def draw_embers():
    now = time.ticks_ms()
    finished = []
    for p, (c0, c1, start, duration) in embers.items():
        t = time.ticks_diff(now, start) / duration  # 0.0 at start, 1.0 at end
        if t >= 1:
            finished.append(p)
            continue
        graphics.set_pen(graphics.create_pen(
            int(c0[0] + (c1[0] - c0[0]) * t),
            int(c0[1] + (c1[1] - c0[1]) * t),
            int(c0[2] + (c1[2] - c0[2]) * t)))
        graphics.pixel(p % WIDTH, p // WIDTH)
    # (You can't delete from a dictionary while looping over it, hence this.)
    for p in finished:
        del embers[p]


# ---- Maze generation --------------------------------------------------------
def open_up(grid, *pixels):
    """Turn wall pixels into passage, with a quick flash."""
    for p in pixels:
        grid[p] = OPEN
        add_ember(p, CARVE_FLASH_RGB, OPEN_RGB, CARVE_FLASH_MS)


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
        add_ember(idx(cx * 2, cy * 2), CARVE_FLASH_RGB, OPEN_RGB, CARVE_FLASH_MS)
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
        add_ember(p, CARVE_FLASH_RGB, BLACK_RGB, CARVE_FLASH_MS)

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


# ---- The explorers ----------------------------------------------------------
move_count = 0  # ticks up on every move by anyone, to know who was where last


class Explorer:
    """
    A simple depth-first explorer. It only "sees" the pixels next to it.
    Each step it moves to a random neighbouring passage it hasn't visited.
    If there isn't one, it steps back the way it came.

    `path` is the list of pixels from its start to where it is now, which
    is exactly the trail we draw.
    """

    def __init__(self, grid, start, goal, colours, pens):
        self.grid = grid
        self.goal = goal
        self.colours = colours   # (r, g, b) tuples, used for embers
        self.pens = pens         # the same colours as ready-made pens
        self.seen = bytearray(WIDTH * HEIGHT)     # 1 = I've been here
        self.on_path = bytearray(WIDTH * HEIGHT)  # 1 = part of my current trail
        self.arrived = [0] * (WIDTH * HEIGHT)     # move_count when I last stepped here
        self.path = []
        self.enter(start)

    def enter(self, p):
        global move_count
        move_count += 1
        self.seen[p] = 1
        self.on_path[p] = 1
        self.arrived[p] = move_count
        self.grid[p] = VISITED
        self.path.append(p)

    def done(self):
        return self.path[-1] == self.goal

    def step(self):
        here = self.path[-1]
        x, y = here % WIDTH, here // WIDTH

        choices = []
        for dx, dy in DIRECTIONS:
            nx, ny = x + dx, y + dy
            if 0 <= nx < WIDTH and 0 <= ny < HEIGHT:
                n = idx(nx, ny)
                if self.grid[n] != WALL and not self.seen[n]:
                    choices.append(n)

        if choices:
            self.enter(random.choice(choices))
        else:
            # Dead end: back up one pixel, leaving a cooling ember behind.
            colour = self.colours[(len(self.path) - 1) % TRAIL_LENGTH]
            p = self.path.pop()
            self.on_path[p] = 0
            add_ember(p, colour, VISITED_RGB, EMBER_MS)


# ---- Victory wave -----------------------------------------------------------
def square_rings(origin):
    """
    Group every pixel on the display by its distance from `origin`, measured
    as squares (like the spotlights): rings[0] is [origin], rings[1] is the
    square of pixels around it, rings[2] the next square out, and so on.

    (To make round ripples instead, use the straight-line distance:
     d = round(math.sqrt(dx * dx + dy * dy)).)
    """
    ox, oy = origin % WIDTH, origin // WIDTH
    rings = [[] for _ in range(WIDTH + HEIGHT)]  # more than enough rings
    for y in range(HEIGHT):
        for x in range(WIDTH):
            d = max(abs(x - ox), abs(y - oy))
            rings[d].append(idx(x, y))
    while not rings[-1]:   # drop the empty rings off the end
        rings.pop()
    return rings


class Wave:
    """A ripple of colour that spreads out across the display from a pixel."""

    def __init__(self, grid, origin, colours):
        self.grid = grid
        self.rings = square_rings(origin)
        self.colours = colours
        self.started = time.ticks_ms()
        self.next_ring = 0

    def finished(self):
        return self.next_ring >= len(self.rings)

    def update(self):
        # How far should the wave have travelled by now?
        reached = time.ticks_diff(time.ticks_ms(), self.started) * WAVE_SPEED // 1000
        # Light up every ring it has reached since last time, as embers that
        # fade from the winner's colours back to whatever the pixel normally
        # is (black wall, dim passage or explored grey).
        while self.next_ring <= reached and not self.finished():
            colour = self.colours[(self.next_ring * 2) % TRAIL_LENGTH]
            for p in self.rings[self.next_ring]:
                add_ember(p, colour, STATE_RGB[self.grid[p]], WAVE_FADE_MS)
            self.next_ring += 1


# ---- Drawing ----------------------------------------------------------------
def draw_square(cx, cy, radius, pen):
    """Outline of a square centred on (cx, cy); parts off the display are skipped."""
    graphics.set_pen(pen)
    for i in range(-radius, radius + 1):
        for x, y in ((cx + i, cy - radius), (cx + i, cy + radius),
                     (cx - radius, cy + i), (cx + radius, cy + i)):
            if 0 <= x < WIDTH and 0 <= y < HEIGHT:
                graphics.pixel(x, y)


def hidden_by_other(explorer, p, explorers):
    """True if another explorer's trail passed over pixel p more recently."""
    for other in explorers:
        if other is not explorer and other.on_path[p] and other.arrived[p] > explorer.arrived[p]:
            return True
    return False


def render(grid, explorers=(), spark=None, flowing=(), hue_shift=0):
    """Draw everything into the graphics buffer (doesn't touch the LEDs)."""
    graphics.set_pen(BLACK)
    graphics.clear()

    draw_label(on_top=False)  # the algorithm's name, underneath everything

    # Every passage pixel, dim or bright depending on whether it's explored.
    for i in range(WIDTH * HEIGHT):
        state = grid[i]
        if state != WALL:
            graphics.set_pen(STATE_PENS[state])
            graphics.pixel(i % WIDTH, i // WIDTH)

    draw_embers()

    # The trails: colour depends on how far along its path the pixel is.
    # Winners' trails flow during the celebration (hue_shift changes).
    for e in explorers:
        shift = hue_shift if e in flowing else 0
        for n, p in enumerate(e.path):
            if hidden_by_other(e, p, explorers):
                continue
            graphics.set_pen(e.pens[(n + shift) % TRAIL_LENGTH])
            graphics.pixel(p % WIDTH, p // WIDTH)

    # Explorer heads and the carving spark are bright white.
    graphics.set_pen(WHITE)
    for e in explorers:
        graphics.pixel(e.path[-1] % WIDTH, e.path[-1] // WIDTH)

    # Each goal gently pulses in its explorer's colour. Drawn after the
    # trails and heads so nothing can ever cover it up.
    pulse = 0.6 + 0.4 * math.sin(time.ticks_ms() / 150)
    for e in explorers:
        r, g, b = e.colours[TRAIL_LENGTH // 4]
        graphics.set_pen(graphics.create_pen(int(r * pulse), int(g * pulse), int(b * pulse)))
        graphics.pixel(e.goal % WIDTH, e.goal // WIDTH)

    if spark is not None:
        graphics.set_pen(WHITE)
        # A spark is one (x, y) point, or a list of points (a scanning bar).
        for x, y in (spark if isinstance(spark, list) else [spark]):
            graphics.pixel(x, y)

    draw_label(on_top=True)  # the name after pressing the flip button


def wait(seconds):
    """
    Keep the current picture on screen for `seconds`.

    Each `yield` is one frame handed back to whoever is calling draw(),
    so the launcher keeps updating the LEDs and checking buttons while we
    wait. It always yields at least once so every picture gets shown.
    """
    end = time.ticks_add(time.ticks_ms(), int(seconds * 1000))
    yield
    while time.ticks_diff(end, time.ticks_ms()) > 0:
        yield


def spotlight(grid, explorers, p, rgb):
    """A square outline that closes in on pixel p, to point it out."""
    pen = graphics.create_pen(*rgb)
    start = time.ticks_ms()
    while True:
        t = time.ticks_diff(time.ticks_ms(), start) / SPOTLIGHT_MS  # 0.0 -> 1.0
        if t >= 1:
            return
        # (1 - t) squared shrinks quickly at first, then slows as it settles.
        radius = round(SPOTLIGHT_RADIUS * (1 - t) ** 2)
        render(grid, explorers)
        draw_square(p % WIDTH, p // WIDTH, radius, pen)
        yield


# ---- The whole show, as one long generator ----------------------------------
# Maze generator names (as used by MAZE_STYLE / MAZE_CYCLE) -> functions.
GENERATORS = {
    "backtracker": carve_backtracker,
    "prim": carve_prim,
    "wilson": carve_wilson,
    "division": carve_division,
    "hunt": carve_hunt_and_kill,
    "eller": carve_eller,
}

# The names shown in the corner (only letters that are in FONT).
LABELS = {
    "backtracker": "BACKTRACKER",
    "prim": "PRIM",
    "wilson": "WILSON",
    "division": "DIVISION",
    "hunt": "HUNT-KILL",
    "eller": "ELLER",
}


def play_forever():
    round_number = 0
    while True:
        grid = bytearray(WIDTH * HEIGHT)  # all zeros = all WALL
        embers.clear()

        style = MAZE_STYLE
        if style == "cycle":
            style = MAZE_CYCLE[round_number % len(MAZE_CYCLE)]
        elif style == "random":
            style = random.choice(MAZE_CYCLE)
        round_number += 1
        carver = GENERATORS[style](grid)
        steps_per_frame = STEPS_PER_FRAME.get(style, 1)
        # Show the algorithm's name on its own for a moment, before carving.
        show_label(LABELS[style])
        hold_end = time.ticks_add(time.ticks_ms(), LABEL_HOLD_MS)
        while time.ticks_diff(hold_end, time.ticks_ms()) > 0:
            render(grid)
            yield from wait(0.02)

        for step, spark in enumerate(carver):
            if step % steps_per_frame == 0:
                render(grid, spark=spark)
                yield from wait(GENERATE_DELAY)

        # Warm starts on the left and its goal is on the right; cool is the
        # opposite. Picking two *different* rows per side means no explorer
        # starts on top of the other's goal.
        warm_start, cool_goal = two_different_rows()   # left edge
        cool_start, warm_goal = two_different_rows()   # right edge
        warm = Explorer(grid, idx(0, warm_start), idx(WIDTH - 1, warm_goal),
                        WARM_COLOURS, WARM_PENS)
        cool = Explorer(grid, idx(WIDTH - 1, cool_start), idx(0, cool_goal),
                        COOL_COLOURS, COOL_PENS)
        explorers = (warm, cool)

        # Point out each starting spot and goal in turn.
        for e in explorers:
            colour = e.colours[TRAIL_LENGTH // 4]
            yield from spotlight(grid, explorers, e.path[0], colour)
            yield from spotlight(grid, explorers, e.goal, colour)

        while not (warm.done() or cool.done()):
            warm.step()
            cool.step()
            render(grid, explorers)
            yield from wait(STEP_DELAY)

        # We have a winner (or two, if they arrived on the same step).
        winners = [e for e in explorers if e.done()]

        # The celebration happens in steps:
        #   1. the loser's trail cools to grey, and a wave of the winner's
        #      colours bursts out from the goal it reached;
        #   2. once the wave has passed, everything except the winning route
        #      fades away to darkness;
        #   3. the winning trail keeps flowing until CELEBRATE_SECONDS is up.
        # From now on we only draw the winners, so nothing covers their trail.
        # (ticks_add needs a whole number, hence int().)
        end_time = time.ticks_add(time.ticks_ms(), int(CELEBRATE_SECONDS * 1000))
        shift = 0

        # Step 1.
        for e in explorers:
            if e not in winners:
                for n, p in enumerate(e.path):
                    add_ember(p, e.colours[n % TRAIL_LENGTH], VISITED_RGB, EMBER_MS)
        waves = [Wave(grid, e.goal, e.colours) for e in winners]
        while not all(w.finished() for w in waves):
            for w in waves:
                w.update()
            shift -= 1
            render(grid, winners, flowing=winners, hue_shift=shift)
            yield from wait(0.02)
        # Let the tail end of the wave finish glowing.
        settle_end = time.ticks_add(time.ticks_ms(), WAVE_FADE_MS)
        while time.ticks_diff(settle_end, time.ticks_ms()) > 0:
            shift -= 1
            render(grid, winners, flowing=winners, hue_shift=shift)
            yield from wait(0.02)

        # Step 2.
        for p in range(WIDTH * HEIGHT):
            if grid[p] != WALL and not any(w.on_path[p] for w in winners):
                add_ember(p, STATE_RGB[grid[p]], BLACK_RGB, EMBER_MS)
                grid[p] = WALL  # dark from now on
        fade_end = time.ticks_add(time.ticks_ms(), EMBER_MS)

        # Step 3: keep flowing until the time is up (and the fade has finished).
        while (time.ticks_diff(end_time, time.ticks_ms()) > 0
               or time.ticks_diff(fade_end, time.ticks_ms()) > 0):
            shift -= 1
            render(grid, winners, flowing=winners, hue_shift=shift)
            yield from wait(0.02)

        # Wipe left to right with a white bar, leaving darkness behind.
        for x in range(WIDTH + 1):
            render(grid, winners, flowing=winners, hue_shift=shift)
            graphics.set_pen(BLACK)
            if x > 0:
                graphics.rectangle(0, 0, x, HEIGHT)
            if x < WIDTH:
                graphics.set_pen(WHITE)
                graphics.line(x, 0, x, HEIGHT)
            yield from wait(WIPE_DELAY)


# ---- The two functions the launcher calls -----------------------------------
def init():
    # Pens (colours ready to draw with) need `graphics`, which only exists
    # once the launcher has set it, so they're created here, not at the top.
    global BLACK, WHITE, STATE_PENS, frames
    global WARM_COLOURS, WARM_PENS, COOL_COLOURS, COOL_PENS
    BLACK = graphics.create_pen(0, 0, 0)
    WHITE = graphics.create_pen(255, 255, 255)
    STATE_PENS = [graphics.create_pen(*c) for c in STATE_RGB]
    WARM_COLOURS = trail_colours(WARM_HUES)
    COOL_COLOURS = trail_colours(COOL_HUES)
    WARM_PENS = [graphics.create_pen(*c) for c in WARM_COLOURS]
    COOL_PENS = [graphics.create_pen(*c) for c in COOL_COLOURS]

    # The VOL buttons, read directly: each is wired to a GPIO pin that reads
    # 0 while the button is held down (PULL_UP keeps it at 1 otherwise).
    global flip_pins, upside_down
    flip_pins = [Pin(n, Pin.IN, Pin.PULL_UP) for n in FLIP_BUTTONS]
    upside_down = load_upside_down()

    frames = play_forever()


def draw():
    check_flip_button()
    next(frames)  # run the show until its next `yield`, i.e. one frame


# ---- Running this file directly (not via the launcher) ----------------------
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
