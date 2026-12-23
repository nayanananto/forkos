"""Generic small-budget Gaussian process lower confidence bound search."""
import itertools
import numpy as np


def bayes(rows, space, rng):
    # Discrete ordered actuators normalized to the unit box. One initial
    # space-filling jump, then fit the same violation score as the harness.
    keys = list(space)
    grid = list(itertools.product(*(space[k] for k in keys)))
    tried = [tuple(r["config"][k] for k in keys) for r in rows]
    grid = [g for g in grid if g not in tried]
    def values(samples):
        return np.array([[space[k].index(v)/(len(space[k])-1)
                          for k,v in zip(keys,p)] for p in samples])
    x, z = values(tried), values(grid)
    def kernel(a, b):
        return np.exp(-np.sum((a[:,None,:]-b[None,:,:])**2, axis=2)/(2*.58**2))
    if len(rows) == 1:
        selected = rng.randrange(len(grid))
    else:
        y = np.log1p([r["loss"] for r in rows])
        y = (y-y.mean()) / max(1e-3, y.std())
        kxx = kernel(x,x) + .03*np.eye(len(x))
        kxz = kernel(x,z)
        weights = np.linalg.solve(kxx, kxz)
        mean = y @ weights
        std = np.sqrt(np.maximum(0, 1 - (kxz*weights).sum(axis=0)))
        selected = int(np.argmin(mean - 1.2*std + np.array([rng.random()*1e-7 for g in grid])))
    return dict(zip(keys, grid[selected]))

