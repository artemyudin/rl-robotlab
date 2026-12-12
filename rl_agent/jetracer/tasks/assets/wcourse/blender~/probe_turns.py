import json
import math

g = json.load(open(r"c:\Users\benja\Documents\agents\robots\LATEST\rl-roboracer\rl_agent\jetracer\tasks\assets\wcourse\goals.json", encoding="utf-8"))["goals"]
g = sorted(g, key=lambda x: int(x["index"]))
p = [x["pos_local_m"][:2] for x in g]
n = len(p)
print("goals", n)
for i in range(n):
    a = p[(i - 1) % n]
    b = p[i]
    c = p[(i + 1) % n]
    v1 = (b[0] - a[0], b[1] - a[1])
    v2 = (c[0] - b[0], c[1] - b[1])
    l2 = math.hypot(*v2)
    ang = math.degrees(math.atan2(v1[0] * v2[1] - v1[1] * v2[0], v1[0] * v2[0] + v1[1] * v2[1]))
    print(f"{i:02d} {g[i]['name']} seg {l2:.2f} turn {ang:+.1f}")
