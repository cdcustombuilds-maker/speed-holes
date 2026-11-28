"""Small immutable bounding-box tree for point and overlap queries (no Fusion)."""


class BoundsIndex:
    def __init__(self, bounds):
        self.bounds = list(bounds)
        self.root = self._build(list(range(len(self.bounds))))

    def _build(self, indices):
        if not indices:
            return None
        boxes = [self.bounds[i] for i in indices]
        box = (min(b[0] for b in boxes), min(b[1] for b in boxes),
               max(b[2] for b in boxes), max(b[3] for b in boxes))
        if len(indices) <= 8:
            return box, indices, None, None
        axis = 0 if box[2] - box[0] >= box[3] - box[1] else 1
        indices.sort(key=lambda i: self.bounds[i][axis] + self.bounds[i][axis + 2])
        middle = len(indices) // 2
        return box, None, self._build(indices[:middle]), self._build(indices[middle:])

    def query(self, box):
        def overlaps(a, b):
            return a[0] <= b[2] and a[2] >= b[0] and a[1] <= b[3] and a[3] >= b[1]

        stack = [self.root] if self.root else []
        while stack:
            bounds, indices, left, right = stack.pop()
            if not overlaps(bounds, box):
                continue
            if indices is not None:
                for index in indices:
                    if overlaps(self.bounds[index], box):
                        yield index
            else:
                stack.extend((right, left))

    def at_point(self, point):
        return self.query((point[0], point[1], point[0], point[1]))
