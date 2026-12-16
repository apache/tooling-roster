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

"""Text written a line at a time with indentation, as every serialiser of a plain-text record writes it:
the agenda, the minutes and committee-info.txt. Shared, because the last of them belongs to the roster as much
as to BAT core."""

from typing import Self, TextIO


def split_lines(text: str) -> list[str]:
    """`text` cut where a reader of what is written will see a line end: "\\n", "\\r\\n" and a
    lone "\\r", which Python's universal newlines and the agenda parser both read as one.

    Every line the writer writes carries its indentation, so a break the writer did not make
    would leave a line at the margin - where a comment's "ok\\r\\r[ consent: jorn" reads as a
    bracket of its own. Not where `str.splitlines` also breaks (form feed, U+0085, U+2028 and
    the rest): the record holds those inside lines (`parser_utils.trim_edge`), the agenda parser
    splits its structure on "\\n" alone, and writing them as breaks would rewrite lines nobody
    changed.
    """
    return text.replace("\r\n", "\n").replace("\r", "\n").split("\n")


class IndentationWriter:
    """Writes indented text, one line at a time.

    Lines are buffered until their break so that each is written stripped of trailing
    whitespace, and a line with nothing but whitespace on it is written as an empty line
    rather than as indentation. Strict in what we write: the parser is lenient about
    whitespace on the way in, so if the writer were not consistent on the way out an agenda
    would come back subtly different from the one that went in, and a hand-made whitespace
    edit would be indistinguishable from a content change. See issue #523.
    """

    def __init__(self, output: TextIO) -> None:
        self._writer = output
        self._indentation = [0]
        # the line being built, and the indentation in force when its first content arrived -
        # captured then, because the level can change before the line ends
        self._pending: list[str] = []
        self._pending_prefix: str | None = None

    @property
    def indentation(self) -> int:
        return self._indentation[-1]

    @indentation.setter
    def indentation(self, indent: int) -> None:
        self._indentation[-1] = indent

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:  # type: ignore
        # A caller may end without a line break - the committee-info footer does - and the
        # pending line would otherwise be dropped on the floor.
        self.flush_pending_line()
        self._writer.flush()

    @property
    def indentation_prefix(self) -> str:
        return " " * self._indentation[-1]

    def level_up(self, indentation_to_add: int) -> None:
        self._indentation.append(self._indentation[-1] + indentation_to_add)

    def level_down(self) -> None:
        if len(self._indentation) > 1:
            self._indentation.pop()
        else:
            raise RuntimeError("tried to call `level_down` without prior `level_up`")

    def write(self, text: str = "") -> None:
        *ended, last = split_lines(text)
        for line in ended:
            self._append(line)
            self.write_line_break()
        if last:
            self._append(last)

    def writeln(self, text: str = "") -> None:
        if text:
            self.write(text)
        self.write_line_break()

    def write_line_break(self) -> None:
        """End the pending line, stripped, and reset for the next one."""
        content = "".join(self._pending).rstrip()
        prefix = self._pending_prefix or ""
        self._pending.clear()
        self._pending_prefix = None
        self._writer.write(f"{prefix}{content}\n" if content else "\n")

    def flush_pending_line(self) -> None:
        """Write a line that was never terminated, without inventing a break for it."""
        content = "".join(self._pending).rstrip()
        prefix = self._pending_prefix or ""
        self._pending.clear()
        self._pending_prefix = None
        if content:
            self._writer.write(f"{prefix}{content}")

    def _append(self, text: str) -> None:
        if text and self._pending_prefix is None:
            self._pending_prefix = self.indentation_prefix
        self._pending.append(text)
