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

"""A plain-text document cut into sections at the matches of a pattern: what comes before the first, each
section between one match and the next, and what comes after the last. Shared, because the parsers of
committee-info.txt, members.txt and the board's agendas all cut their files this way, and the first of
them belongs to the roster as much as to BAT core.

A section comes back as the text holds it, its surrounding blank lines aside. Aligning it for the agenda's
item patterns is the agenda's own business (`app.parsers.parser_utils.get_section`).
"""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import re


def create_idx(data: str, expression: re.Pattern) -> list:
    """
    Finds a list of matches within a given data string.

        Parameters:
            data (string): a string to be searched through
            expression (re.Pattern): a pattern to be searched for within data

        Returns:
            (list): a list of re.Matches
    """
    return list(expression.finditer(data))


def get_data_before_section(section: int, idx: list[re.Match], data: str) -> str:
    if len(idx) == 0:
        return data
    else:
        return data[0 : idx[section].span()[0]].rstrip()


def get_tail_data(idx: list[re.Match], data: str) -> str:
    if len(idx) == 0:
        return data
    else:
        return data[idx[-1].span()[1] + 1 :].strip()


def _fragment(data: str, start: int, end: int) -> str:
    """`data` from `start` to `end`, or to its end where `end` is -1, without the blank lines around it."""
    return data[start:].strip("\n") if end == -1 else data[start:end].strip("\n")


def get_section(section: int, idx: list[re.Match], data: str) -> str:
    """
    Returns a very specific chunk of a multiline input string
    Args:
        section (int): an address in the idx representing the chunk we want
        idx (list[re.Match]): a list of re.Match objects
        data (str): the multiline string to process

    Returns:
        a specific chunk of the given input string, based on an index
    """

    if len(idx) == 0:
        return ""
    elif len(idx) == 1:
        return _fragment(data, idx[0].span()[1], -1)
    else:
        if section == 0:
            s_start = idx[0].span()[1]
            s_end = idx[1].span()[0]  # the header ends right before the next section starts
        elif section == len(idx) - 1:
            s_start = idx[-1].span()[1]  # the attachments begin right after their title
            s_end = -1
        else:
            s_start = idx[section].span()[1]
            s_end = idx[section + 1].span()[0]  # one line before the start of the next section

    return _fragment(data, s_start, s_end)
