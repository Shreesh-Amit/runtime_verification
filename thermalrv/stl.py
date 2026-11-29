"""A small past-time Signal Temporal Logic (STL) language: parser and online monitor.

Why our own and not RTAMT: RTAMT's dense-time *online* monitor (version 0.4.10)
gave wrong results for `historically` and `once` when fed one sample at a time,
which is how this framework uses it. Its offline evaluator is correct, so
tests/test_stl_vs_rtamt.py checks this module against it.

The language
------------
A formula is checked at every sample, so every property is an invariant: the
"always" (G) of the proposal is implicit and must not be written.

    formula :=  NAME op NUMBER              e.g.  T_max <= 75
             |  not formula
             |  formula and formula
             |  formula or formula
             |  formula -> formula           implication
             |  historically[a:b] formula    held during the whole window
             |  once[a:b] formula            held at some point in the window
             |  ( formula )
    op      :=  <  <=  >  >=  ==

The window [a:b] is in seconds and looks into the past: at time t it covers
[t - b, t - a]. Only past-time operators are offered because the monitor runs
online: it can only judge what has already happened.

Robustness
----------
Every formula evaluates to a number, its robustness, instead of just true or
false:

    positive  the formula holds, with that much margin
    negative  the formula is violated, by that much
    e.g. for "T_max <= 75": T_max = 70 gives +5, T_max = 78 gives -3.

Rules: not -> minus, and -> min, or -> max, a -> b -> max(-a, b),
historically -> min over the window, once -> max over the window.

Signals
-------
Samples arrive with their real timestamps, which need not be evenly spaced
(see OS-induced jitter in the proposal). A sample's value is taken to hold
until the next sample arrives ("piecewise-constant" signals, as in RTAMT).
"""

import math
import re
from collections import deque

INF = math.inf

# Limits that keep a user's formula from using unbounded memory or time.
MAX_FORMULA_LENGTH = 500
MAX_NESTING = 10
MAX_WINDOW_SECONDS = 600.0


class SpecError(ValueError):
    """A formula or specification that the framework refuses to accept."""


# --- Formula nodes ----------------------------------------------------------
#
# Each node has update(t, signals) -> robustness at time t. update() must be
# called exactly once per sample, in time order, because temporal nodes keep a
# history of their child's past values.


class Compare:
    """NAME op NUMBER, e.g. T_max <= 75."""

    def __init__(self, signal, op, value):
        self.signal, self.op, self.value = signal, op, value

    def update(self, t, signals):
        x = signals[self.signal]
        if self.op in ("<", "<="):
            return self.value - x
        if self.op in (">", ">="):
            return x - self.value
        return -abs(x - self.value)  # "=="

    def __str__(self):
        return f"{self.signal} {self.op} {self.value:g}"


class Not:
    def __init__(self, child):
        self.child = child

    def update(self, t, signals):
        return -self.child.update(t, signals)

    def __str__(self):
        return f"not ({self.child})"


class Binary:
    """and / or / ->. Both children are always updated (no short-circuit),
    so that temporal nodes inside them never miss a sample."""

    def __init__(self, op, left, right):
        self.op, self.left, self.right = op, left, right

    def update(self, t, signals):
        a = self.left.update(t, signals)
        b = self.right.update(t, signals)
        if self.op == "and":
            return min(a, b)
        if self.op == "or":
            return max(a, b)
        return max(-a, b)  # "->"

    def __str__(self):
        return f"({self.left}) {self.op} ({self.right})"


class Temporal:
    """historically[a:b] and once[a:b].

    Keeps the child's past robustness values as (time, value) pairs. Each value
    holds from its time until the next pair's time. At time t, the window is
    [t - b, t - a]; the result is the min (historically) or max (once) of all
    values whose holding interval overlaps the window.
    """

    def __init__(self, op, lo, hi, child):
        self.op, self.lo, self.hi, self.child = op, lo, hi, child
        self.history = deque()

    def update(self, t, signals):
        self.history.append((t, self.child.update(t, signals)))

        # Forget the oldest value once the *next* value started before the
        # window: the oldest one then stopped holding before the window began.
        while len(self.history) >= 2 and self.history[1][0] <= t - self.hi:
            self.history.popleft()

        # Values that started before the end of the window (t - a). With
        # a > 0, the newest values are not in the window yet.
        in_window = [value for (time, value) in self.history if time <= t - self.lo]

        if self.op == "historically":
            # An empty window has no counter-example, so it holds.
            return min(in_window) if in_window else INF
        return max(in_window) if in_window else -INF

    def __str__(self):
        return f"{self.op}[{self.lo:g}:{self.hi:g}]({self.child})"


def stored_samples(node):
    """How many (time, value) pairs the formula's temporal operators hold now.

    This is the monitor's memory: it grows with each window's length divided by
    the sampling period, and with the number of temporal operators.
    """
    own = len(node.history) if isinstance(node, Temporal) else 0
    children = [getattr(node, name) for name in ("child", "left", "right") if hasattr(node, name)]
    return own + sum(stored_samples(child) for child in children)


# --- Parser -------------------------------------------------------------------

TOKEN = re.compile(
    r"\s*(?:"
    r"(?P<number>-?\d+(?:\.\d+)?)"
    r"|(?P<name>[A-Za-z_][A-Za-z0-9_]*)"
    r"|(?P<symbol><=|>=|==|->|[<>()\[\]:])"
    r")"
)
COMPARISONS = ("<", "<=", ">", ">=", "==")
TEMPORAL = ("historically", "once")
KEYWORDS = ("not", "and", "or") + TEMPORAL


def tokenize(text):
    tokens, pos = [], 0
    text = text.rstrip()
    while pos < len(text):
        match = TOKEN.match(text, pos)
        if not match or match.end() == pos:
            raise SpecError(f"unexpected character at position {pos}: {text[pos:pos + 10]!r}")
        kind = match.lastgroup
        value = match.group(kind)
        tokens.append((kind, float(value) if kind == "number" else value))
        pos = match.end()
    return tokens


class Parser:
    """Recursive-descent parser. Precedence, loosest first: ->, or, and, not/temporal.

    "a -> b -> c" means "a -> (b -> c)".
    """

    def __init__(self, text, allowed_signals):
        if len(text) > MAX_FORMULA_LENGTH:
            raise SpecError(f"formula is longer than {MAX_FORMULA_LENGTH} characters")
        self.tokens = tokenize(text)
        self.pos = 0
        self.allowed = set(allowed_signals)
        self.depth = 0

    # Helpers.
    def peek(self):
        return self.tokens[self.pos] if self.pos < len(self.tokens) else (None, None)

    def take(self, expected=None):
        kind, value = self.peek()
        if kind is None:
            raise SpecError("formula ends too early")
        if expected is not None and value != expected:
            raise SpecError(f"expected {expected!r} but found {value!r}")
        self.pos += 1
        return kind, value

    def number(self):
        kind, value = self.take()
        if kind != "number":
            raise SpecError(f"expected a number but found {value!r}")
        return value

    # Grammar rules.
    def parse(self):
        node = self.implication()
        if self.pos != len(self.tokens):
            raise SpecError(f"unexpected {self.peek()[1]!r} after the end of the formula")
        return node

    def implication(self):
        left = self.disjunction()
        if self.peek()[1] == "->":
            self.take()
            return Binary("->", left, self.implication())
        return left

    def disjunction(self):
        node = self.conjunction()
        while self.peek()[1] == "or":
            self.take()
            node = Binary("or", node, self.conjunction())
        return node

    def conjunction(self):
        node = self.unary()
        while self.peek()[1] == "and":
            self.take()
            node = Binary("and", node, self.unary())
        return node

    def unary(self):
        self.depth += 1
        if self.depth > MAX_NESTING:
            raise SpecError(f"formula is nested more than {MAX_NESTING} levels deep")
        kind, value = self.peek()

        if value == "not":
            self.take()
            node = Not(self.unary())
        elif value in TEMPORAL:
            node = self.temporal()
        elif value == "(":
            self.take("(")
            node = self.implication()
            self.take(")")
        elif value in ("always", "eventually"):
            raise SpecError(
                f"'{value}' is not supported: every property is already checked at "
                "every sample, and only past-time operators (historically, once) are offered"
            )
        elif kind == "name":
            node = self.comparison()
        else:
            raise SpecError(f"unexpected {value!r}")

        self.depth -= 1
        return node

    def temporal(self):
        _, op = self.take()
        self.take("[")
        lo = self.number()
        self.take(":")
        hi = self.number()
        self.take("]")
        if not 0 <= lo <= hi <= MAX_WINDOW_SECONDS:
            raise SpecError(f"window [{lo:g}:{hi:g}] must satisfy 0 <= a <= b <= {MAX_WINDOW_SECONDS:g}")
        return Temporal(op, lo, hi, self.unary())

    def comparison(self):
        _, signal = self.take()
        if signal in KEYWORDS:
            raise SpecError(f"unexpected keyword {signal!r}")
        if signal not in self.allowed:
            raise SpecError(
                f"unknown signal {signal!r}; allowed signals are: {', '.join(sorted(self.allowed))}"
            )
        _, op = self.take()
        if op not in COMPARISONS:
            raise SpecError(f"expected a comparison after {signal!r} but found {op!r}")
        return Compare(signal, op, self.number())


def parse(text, allowed_signals):
    """Parse a formula. Raises SpecError if it is not valid."""
    return Parser(text, allowed_signals).parse()
