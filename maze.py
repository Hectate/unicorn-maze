from galactic import GalacticUnicorn
from picographics import PicoGraphics, DISPLAY_GALACTIC_UNICORN
import time

# create a PicoGraphics framebuffer to draw into
graphics = PicoGraphics(display=DISPLAY_GALACTIC_UNICORN)

# create our GalacticUnicorn object
gu = GalacticUnicorn()

# start position for scrolling (off the side of the display)
scroll = float(-GalacticUnicorn.WIDTH)

# message to scroll
MESSAGE = "This is a test!"

# pen colours to draw with
BLACK = graphics.create_pen(0, 0, 0)
YELLOW = graphics.create_pen(180, 180, 0)
WHITE = graphics.create_pen(100, 100, 100)

while True:
    # determine the scroll position of the text
    width = graphics.measure_text(MESSAGE, 1)
    scroll += 0.25
    if scroll > width:
      scroll = float(-GalacticUnicorn.WIDTH)

    # clear the graphics object
    graphics.set_pen(BLACK)
    graphics.clear()

    # draw the text
    graphics.set_pen(YELLOW)
    graphics.text(MESSAGE, round(0 - scroll), 2, -1, 0.55)

    # draw a border
    graphics.set_pen(WHITE)
    graphics.line(0, 0, GalacticUnicorn.WIDTH, 0)
    graphics.line(0, GalacticUnicorn.HEIGHT -1, GalacticUnicorn.WIDTH, GalacticUnicorn.HEIGHT -1)
    graphics.line(0, 0, 0, GalacticUnicorn.HEIGHT -1)
    graphics.line(GalacticUnicorn.WIDTH -1, 0, GalacticUnicorn.WIDTH -1, GalacticUnicorn.HEIGHT -1)

    # update the display
    gu.update(graphics)

    time.sleep(0.02)