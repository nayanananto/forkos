BASE = dict(threads=3, preset="fast", pool=2, cache=0, nice=0)
SPACE = dict(threads=[1, 2, 3, 4, 6],
             preset=["medium", "fast", "veryfast", "superfast", "ultrafast"],
             pool=[1, 2, 4, 8], cache=[0, 16, 64, 256], nice=[0, 5, 15])
