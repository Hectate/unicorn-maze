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
from galactic import GalacticUnicorn

graphics = None  # the launcher (or the bottom of this file) fills this in

WIDTH = GalacticUnicorn.WIDTH    # 53
HEIGHT = GalacticUnicorn.HEIGHT  # 11
COLS = (WIDTH + 1) // 2          # 27 maze cells across
ROWS = (HEIGHT + 1) // 2         # 6 maze cells down

# ---- Settings you can tweak -------------------------------------------------
GENERATE_DELAY = 0.005   # seconds between carving steps
STEP_DELAY = 0.05        # seconds between explorer steps
CELEBRATE_SECONDS = 3    # how long the winner's trail flows
WIPE_DELAY = 0.02        # seconds per column of the wipe
TRAIL_LENGTH = 60        # pixels of path before a trail's colours repeat

CARVE_FLASH_MS = 400     # how long freshly carved passages glow
EMBER_MS = 1500          # how long abandoned trail takes to cool down

OPEN_RGB = (25, 25, 60)          # unexplored passage (dim blue)
VISITED_RGB = (150, 150, 170)    # explored passage (brighter)
CARVE_FLASH_RGB = (110, 110, 220)

WARM_HUES = (0.0, 0.14)   # red -> orange -> yellow
COOL_HUES = (0.48, 0.80)  # cyan -> blue -> purple

# ---- What each pixel can be ------------------------------------------------
# The whole maze is one bytearray with one byte per LED (index = y*WIDTH + x).
WALL = 0       # nothing there
OPEN = 1       # passage nobody has visited yet (dim)
VISITED = 2    # passage at least one explorer has visited (brighter)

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
def carve_maze(grid):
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
            cell = idx(cx * 2, cy * 2)            # the new cell
            for p in (wall, cell):
                grid[p] = OPEN
                add_ember(p, CARVE_FLASH_RGB, OPEN_RGB, CARVE_FLASH_MS)
            stack.append((cx, cy))
            yield cx * 2, cy * 2
        else:
            stack.pop()  # dead end: back up
            if stack:
                yield stack[-1][0] * 2, stack[-1][1] * 2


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


# ---- Drawing ----------------------------------------------------------------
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
        graphics.pixel(spark[0], spark[1])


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


# ---- The whole show, as one long generator ----------------------------------
def play_forever():
    while True:
        grid = bytearray(WIDTH * HEIGHT)  # all zeros = all WALL
        embers.clear()

        for spark in carve_maze(grid):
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

        while not (warm.done() or cool.done()):
            warm.step()
            cool.step()
            render(grid, explorers)
            yield from wait(STEP_DELAY)

        # We have a winner (or two, if they arrived on the same step).
        winners = [e for e in explorers if e.done()]

        # The loser's trail turns to embers and cools away, and from now on
        # we only draw the winners, so nothing covers up the winning trail.
        for e in explorers:
            if e not in winners:
                for n, p in enumerate(e.path):
                    add_ember(p, e.colours[n % TRAIL_LENGTH], VISITED_RGB, EMBER_MS)

        end_time = time.ticks_add(time.ticks_ms(), CELEBRATE_SECONDS * 1000)
        shift = 0
        while time.ticks_diff(end_time, time.ticks_ms()) > 0:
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
    STATE_PENS = [BLACK, graphics.create_pen(*OPEN_RGB), graphics.create_pen(*VISITED_RGB)]
    WARM_COLOURS = trail_colours(WARM_HUES)
    COOL_COLOURS = trail_colours(COOL_HUES)
    WARM_PENS = [graphics.create_pen(*c) for c in WARM_COLOURS]
    COOL_PENS = [graphics.create_pen(*c) for c in COOL_COLOURS]
    frames = play_forever()


def draw():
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
