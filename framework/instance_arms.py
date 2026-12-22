"""Batched online emitters for offline instance discovery. Minimize archive loss."""
from math import isfinite, sqrt
from random import Random


def vector(values, size):
    if (not isinstance(values, (tuple, list)) or len(values) != size
            or any(type(x) not in (int, float) or not isfinite(x) or not 0 <= x <= 1
                   for x in values)):
        raise ValueError(f"expected {size} normalized coordinates")
    return list(values)


def descriptor(row, config):
    shape = vector(row["structural"], config["structural_dim"])
    if config["arm"] != "Gen-F":
        return shape
    behavior = vector(row["response"], config["response_dim"])
    # Both blocks span half the squared diagonal even if their dimensions differ.
    return [x / sqrt(2 * len(block)) for block in (shape, behavior) for x in block]


def loss(gain):
    return .5 - .5 * gain / (.1 + abs(gain))


def nearest(point, centers):
    return min(range(len(centers)), key=lambda i: sum(
        (x - y) ** 2 for x, y in zip(point, centers[i], strict=True)))


def cvt(config):
    """Fixed Lloyd iterations in scaled space, independent of all solver outcomes."""
    rng = Random(config["seed"])
    def draw():
        return descriptor({"structural": [rng.random() for _ in range(config["structural_dim"])],
                           "response": [rng.random() for _ in range(config["response_dim"])]},
                          config)
    centers = [draw() for _ in range(config["cells"])]
    cloud = [draw() for _ in range(64 * len(centers))]
    for _ in range(12):
        groups = [[] for _ in centers]
        for point in cloud:
            groups[nearest(point, centers)].append(point)
        centers = [[sum(col) / len(group) for col in zip(*group)] if group else old
                   for old, group in zip(centers, groups)]
    return centers


class Emitter:
    """One reproducible proposal stream for one lane, with one family per stream."""

    def __init__(self, config, lane):
        self.dim = config["dimension"]
        self.arm = config["arm"]
        self.lane = lane
        seed = config["seed"] + 104729 * (lane + 1)
        self.random = Random(seed)
        self.kind = "random"
        if self.arm == "Gen-A":
            return
        import numpy as np
        from fcmaes import decpp, diversifier
        from scipy.optimize import Bounds

        self.rng = np.random.default_rng(seed)
        self.kind = "elites" if lane < (len(config["families"]) + 1) // 2 else "de"
        self.lo, self.hi = np.zeros(self.dim), np.ones(self.dim)
        self.mutate = diversifier.iso_dd_
        if self.kind == "de":
            self.de = decpp.DE_C(self.dim, Bounds(self.lo, self.hi), popsize=4, rg=self.rng)
            self.population = []
            self.feedback = []

    def ask(self, pool):
        if self.kind == "de":
            if not self.population:
                self.population = list(self.de.ask().tolist())
            return self.population.pop(0)
        if self.kind == "elites" and pool:
            import numpy as np

            a, b = [np.array([self.random.choice(pool)]) for _ in range(2)]
            return self.mutate(a, b, self.lo, self.hi, self.rng, .075, .35)[0].tolist()
        return [self.random.random() for _ in range(self.dim)]

    def tell(self, improvement):
        if self.kind == "de":
            self.feedback.append(improvement)
            if not self.population:
                import numpy as np

                if self.de.tell(np.asarray(self.feedback)) < 0:
                    raise RuntimeError("DE feedback failed")
                self.feedback.clear()


class Search:
    """Freeze a whole batch before dispatch. Commit feedback in proposal order."""

    def __init__(self, config):
        self.config = config
        self.centers = cvt(config)
        self.elites = {}
        self.emitters = [Emitter(config, i) for i in range(len(config["families"]))]

    def proposals(self, batch):
        cfg = self.config
        for i, (family, emitter) in enumerate(zip(cfg["families"], self.emitters)):
            pool = [row["theta"] for (f, _), row in sorted(self.elites.items()) if f == family]
            kind = emitter.kind
            seeds = cfg.get("warm", {}).get(family, [])
            peers = [j for j in range(i) if cfg["families"][j] == family]
            if batch == 0 and kind == "elites" and len(peers) < len(seeds):
                point = seeds[len(peers)]
                kind = "warm"
            else:
                point = emitter.ask(pool)
            yield dict(batch=batch, lane=i, family=family, parent=cfg["parents"][family],
                       emitter=kind, theta=vector(point, cfg["dimension"]))

    def commit(self, rows):
        previous = dict(self.elites)
        for emitter, row in zip(self.emitters, rows, strict=True):
            if row["status"] != "checked":
                emitter.tell(2.0)
                continue
            row["cell"] = nearest(descriptor(row, self.config), self.centers)
            key = row["family"], row["cell"]
            prior = previous.get(key)
            score = loss(row["gain"])
            # New cells outrank any improvement of an occupied cell.
            emitter.tell(score - (loss(prior["gain"]) if prior else 2.0))
            if key not in self.elites or row["gain"] > self.elites[key]["gain"]:
                self.elites[key] = row
