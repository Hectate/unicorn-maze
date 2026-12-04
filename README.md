# Unicorn Maze

A maze race for Pimoroni's [Galactic Unicorn](https://github.com/pimoroni/pimoroni-pico/blob/main/micropython/modules/galactic_unicorn/README.md) (53×11 LEDs), written in MicroPython.

A random maze is carved out, then two explorers race through it in opposite directions: **warm** (reds/yellows) from left to right and **cool** (blues/purples) from right to left. Neither knows the way, so each one wanders and backs out of dead ends until it finds its exit. The maze generator changes each round (six algorithms in turn).

**▶ [Try it in your browser](https://hectate.github.io/unicorn-maze/maze_race.html)**: a simulated board running a JavaScript copy of the same program, no hardware needed. It also includes brief descriptions of each maze algorithm used, as well as additional controls not available when running on the board. A **Board** dropdown previews how it would look on the 16×16 [Stellar Unicorn](https://github.com/pimoroni/pimoroni-pico/tree/main/micropython/modules/stellar_unicorn) and 32×32 [Cosmic Unicorn](https://github.com/pimoroni/pimoroni-pico/tree/main/micropython/modules/cosmic_unicorn).

## Files

| File | What it is |
| --- | --- |
| [maze_explorer.py](maze_explorer.py) | The maze race itself |
| [maze_crawler.py](maze_crawler.py) | The maze crawler: one explorer, a first-person view beside a map that's revealed as it explores |
| [main.py](main.py) | The board's launcher menu, with both mazes added |
| [maze_race.html](maze_race.html) | The browser version linked above |
| [maze_crawler.html](maze_crawler.html) | The browser version of the maze crawler, where it was prototyped |

## Changes to the board's original program

The Galactic Unicorn ships with a `main.py` that shows "PRESS A B C OR D!" and lets you pick an effect. This repo's [main.py](main.py) is that same launcher with two changes: **button B now starts the maze crawler** (`maze_crawler.py`) instead of `supercomputer`, and **button D starts the maze race** (`maze_explorer.py`) instead of `retroprompt`.

Both maze files also run on their own (for example with "Run current file" in MicroPico).

## Controls on the board

| Button | What it does |
| --- | --- |
| **B** (from the launcher menu) | Start the maze crawler |
| **D** (from the launcher menu) | Start the maze race |
| **A, B, C or D** (while running) | Reset back to the menu |
| **LUX +/−** | Brightness up/down |
| **VOL +/−** | For a board mounted the other way up: the race flips the algorithm name, the crawler turns its whole picture round (one setting for both, remembered in `maze_settings.txt`) |
| **ZZZ** | Sleep (fade the display out) |

## Setup

1. Copy `maze_explorer.py`, `maze_crawler.py` and `main.py` to the Galactic Unicorn (for example with Thonny or MicroPico in VS Code).
2. Keep the other effects `main.py` imports (`fire.py`, `rainbow.py`) on the board, or remove those buttons from `main.py`.
3. Reset the board and press **D** for the race or **B** for the crawler.

Settings such as speeds, colours and which algorithm to use are at the top of `maze_explorer.py` and `maze_crawler.py`, with a comment for each.
