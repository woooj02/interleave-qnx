"""Portable seeded actor sampling, shared by experiment generation and audits."""

MASK = (1 << 64) - 1
POLICY = "uniform_enabled_splitmix64_v1"


class SplitMix64:
    def __init__(self, seed):
        if type(seed) is not int or not 0 <= seed <= MASK:
            raise ValueError("Sampling seed must be an unsigned 64-bit integer")
        self.state = seed

    def next(self):
        self.state = (self.state + 0x9E3779B97F4A7C15) & MASK
        value = self.state
        value = ((value ^ (value >> 30)) * 0xBF58476D1CE4E5B9) & MASK
        value = ((value ^ (value >> 27)) * 0x94D049BB133111EB) & MASK
        return value ^ (value >> 31)

    def index(self, size):
        if type(size) is not int or not 1 <= size <= MASK:
            raise ValueError("Sampling requires a nonempty eligible domain")
        threshold = ((-size) & MASK) % size
        while True:
            value = self.next()
            if value >= threshold:
                return value % size


def trial_seed(seed, repetition, index):
    # Separate reproducible trial streams; this is not a cryptographic RNG.
    stream = SplitMix64((seed + repetition * 0xD1B54A32D192ED03 + index * 0x9E3779B97F4A7C15) & MASK)
    return stream.next()


def placement_index(seed, size):
    return SplitMix64(seed ^ 0xA0761D6478BD642F).index(size)
