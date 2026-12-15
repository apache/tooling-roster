# Licensed to the Apache Software Foundation (ASF) under one
# or more contributor license agreements.  See the NOTICE file
# distributed with this work for additional information
# regarding copyright ownership.  The ASF licenses this file
# to you under the Apache License, Version 2.0 (the
# "License"); you may not use this file except in compliance
# with the License.  You may obtain a copy of the License at
#
#   http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing,
# software distributed under the License is distributed on an
# "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY
# KIND, either express or implied.  See the License for the
# specific language governing permissions and limitations
# under the License.

"""A unified diff of two lists of lines that does not report a line changed for being common. Shared,
because committee-info.txt belongs to the roster and the agenda to BAT core, and both are diffed for a
reader.

`difflib.unified_diff` matches with `SequenceMatcher`'s autojunk on: in a sequence of 200 lines or
more, a line that makes up more than 1% of it - a blank line, a `=====` rule - is never used to anchor
a match, so one beside a real change can be reported removed and added though nothing changed it.

Autojunk off everywhere is no answer: the matcher is then quadratic in those lines, and one line added
to an 8,000-line agenda took 5.8 seconds against difflib's 0.07. So the whole is matched as difflib
matches it, and only what that leaves unmatched on both sides is matched again with autojunk off, within
a budget.
"""

from __future__ import annotations

import difflib
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

_BUDGET: Final = 100_000
"""What matching the gaps again may cost in one diff, summed over the gaps matched. A gap of `m` and `n`
lines costs `m * n * min(m, n)` and `_PER_GAP`. The first part bounds its work up to a constant: each
search for a longest match reads at most `m * n` pairs of lines, there are at most twice as many searches
as blocks found and one more, and there are at most `min(m, n)` blocks. A gap that costs more than what
is left keeps the lines difflib left unmatched.

The work is not the same for each unit of cost, so the budget is set by the costliest shapes measured:
one blank line against 99,898 blank lines took 0.10 s and 8.3 MiB more than difflib (0.05 s, 3.8 MiB),
and 609 gaps of 4 lines each way took 0.07 s more than difflib (0.54 s)."""

_PER_GAP: Final = 100
"""What each gap matched again costs besides its lines, for the matcher it is given. Without it a gap of
one line each way would cost 1, and the budget would let 100,000 such gaps be matched again."""


class _Matcher(difflib.SequenceMatcher[str]):
    """difflib's matching blocks, and between them, where both sides have lines left and the budget allows,
    the blocks that autojunk off finds there."""

    def __init__(self, a: Sequence[str], b: Sequence[str]) -> None:
        self._a, self._b = a, b
        super().__init__(None, a, b)

    def get_matching_blocks(self) -> list[difflib.Match]:
        refined: list[difflib.Match] = []
        i = j = 0
        budget = _BUDGET
        for block in super().get_matching_blocks():
            m, n = block.a - i, block.b - j
            cost = m * n * min(m, n) + _PER_GAP
            if m * n and cost <= budget:
                budget -= cost
                gap = difflib.SequenceMatcher(None, self._a[i : block.a], self._b[j : block.b], autojunk=False)
                refined += [difflib.Match(i + k.a, j + k.b, k.size) for k in gap.get_matching_blocks()[:-1]]
            refined.append(block)
            i, j = block.a + block.size, block.b + block.size
        return refined


def unified_diff(
    a: Sequence[str], b: Sequence[str], fromfile: str = "", tofile: str = "", lineterm: str = "\n"
) -> Iterator[str]:
    """What `difflib.unified_diff(a, b, fromfile, tofile, lineterm=lineterm)` writes, line for
    line, from the matcher above: three lines of context, as difflib gives by default."""
    for index, group in enumerate(_Matcher(a, b).get_grouped_opcodes()):
        if index == 0:
            yield f"--- {fromfile}{lineterm}"
            yield f"+++ {tofile}{lineterm}"
        first, last = group[0], group[-1]
        yield f"@@ -{_range(first[1], last[2])} +{_range(first[3], last[4])} @@{lineterm}"
        for tag, i1, i2, j1, j2 in group:
            if tag == "equal":
                yield from (f" {line}" for line in a[i1:i2])
                continue
            yield from (f"-{line}" for line in a[i1:i2])
            yield from (f"+{line}" for line in b[j1:j2])


def _range(start: int, stop: int) -> str:
    """A hunk's range as `@@` writes it: `first,length`, the length left out where it is 1, and the
    line before the hunk named where it is 0."""
    length = stop - start
    if length == 1:
        return f"{start + 1}"
    return f"{start + 1 if length else start},{length}"
