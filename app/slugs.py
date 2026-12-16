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


"""How a name becomes an id.

BAT identifies a committee, an office or an anchor by a slug derived from its name, and the same
name has to slugify to the same id everywhere or a body gets two pages and half its history each.
That is the whole subject of this module: text in, id out.

It is deliberately not part of `app.utils`. These four functions are what the agenda and
committee-info parsers need from the application, and `utils` reaches for quart, asfquart and the
session - so a parser that wanted one slug imported a web server. Splitting them is what takes
that off the parsers' path; `tests/test_import_cost.py` is what keeps it off.

Nothing belongs here that is not about turning text into an identifier.
"""

from __future__ import annotations

import functools
import re
import unicodedata

from app import aliases

_PUNCTUATION = r"""!"#$%&'()*+,./:;<=>?@[\]^_`{|}~"""
_RE_PUNCTUATION = re.compile(f"[{re.escape(_PUNCTUATION)}]")


def slugify(value: str, replace_space: str = "-") -> str:
    """Slugifies the input string to be used e.g. as HTML IDs and in URLs."""
    # transliterate accented/diacritic characters to their plain ASCII equivalent
    # (e.g. "é" -> "e") so the result is safe to use as a URL fragment.
    ascii_value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    slug = _RE_PUNCTUATION.sub("", ascii_value)
    return slug.replace(" ", replace_space).lower()


def slugify_whimsy(value: str) -> str:
    """Slugifies the input string to be used e.g. as HTML IDs."""
    slug = _RE_PUNCTUATION.sub("_", str(value))
    return slug.replace(" ", "_")


# Cached because this is the innermost call of reading the minutes: attributing one resolution
# tries a name at every length it might be, and each try normalises, strips accents, folds case and
# runs two regexes. Measured at 5.1us a call and 0.16us cached. Not pure for the life of the process:
# `aliases.fold_previous_names` changes what a name resolves to, and clears this cache when it does.
@functools.lru_cache(maxsize=8192)
def slugify_committee(committee_or_office_name: str) -> str:
    # convert the committee / office name to a canonical version and slugify the result
    # this will ensure that throughout BAT the same id is used for a committee / office.
    canonical_name = aliases.canonical_id_for_committee_or_office(committee_or_office_name)
    return slugify(canonical_name, "")


def slugify_office(office_name: str) -> str:
    canonical_name = aliases.canonical_id_for_committee_or_office(office_name)
    return slugify(canonical_name)
