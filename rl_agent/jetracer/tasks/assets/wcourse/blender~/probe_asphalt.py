from PIL import Image

im = Image.open(r"c:\Users\benja\Documents\agents\robots\LATEST\rl-roboracer\unity6.6\Assets\Race_Track_Construction_Kit\Textures\Race_Track_Base_c.tif")
w, h = im.size
px = im.load()

def brightness(x, y):
    r, g, b = px[x, y]
    return (r + g + b) / 3.0

# Scan the middle row and middle column for bright runs.
mid_y = h // 2
print("row", mid_y)
run = None
for x in range(w):
    bright = brightness(x, mid_y) > 140
    if bright and run is None:
        run = x
    if not bright and run is not None:
        print(" bright x", run, x - 1, "width", x - run)
        run = None
if run is not None:
    print(" bright x", run, w - 1)

mid_x = w // 2
print("col", mid_x)
run = None
for y in range(h):
    bright = brightness(mid_x, y) > 140
    if bright and run is None:
        run = y
    if not bright and run is not None:
        print(" bright y", run, y - 1, "height", y - run)
        run = None
if run is not None:
    print(" bright y", run, h - 1)
