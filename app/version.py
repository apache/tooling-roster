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

"""What this build is, read from the git checkout this file is in: the version and the commit the footer states,
and where that commit can be read. Read once, as the app is built (`app.webapp` imports this). Taken from the Board
Agenda Tool's `app/version.py` (apache/tooling-agenda)."""

import pathlib

REPOSITORY_URL = "https://github.com/apache/tooling-roster"
"""The repository this is built from."""

UNDEFINED = "undefined"
"""What the version and the commit read when neither could be determined."""


def _from_git() -> tuple[str, str] | None:
    """The version and the commit, where the app runs from a git checkout, as each deployment does (pipservice).
    The version names the next minor release and how many commits have gone in since the last tag:
    `v0.1.0.dev60-c050765` is 60 commits after `v0.0.0`, which is where it counts from without a tag."""
    try:
        from dunamai import Version
    except ImportError:
        return None
    try:
        # the checkout this file is in, not the process's working directory, which may be another checkout
        version = Version.from_git(path=pathlib.Path(__file__).resolve().parent.parent)
    except RuntimeError, OSError:
        return None
    commit = version.serialize(format="{commit}")
    if version.distance == 0:
        return version.serialize(format="v{base}"), commit
    dirty = "+dirty" if version.dirty else ""
    return f"{version.bump(1).serialize(format='v{base}.dev{distance}-{commit}')}{dirty}", commit


def get_commit_url(commit: str) -> str | None:
    """Where this build's commit can be read, or None where there is no commit to read: a link to
    `/commit/undefined` would be a 404 in the place a reader expects the commit this is running."""
    if commit == UNDEFINED:
        return None
    return f"{REPOSITORY_URL}/commit/{commit}"


VERSION, COMMIT = _from_git() or (UNDEFINED, UNDEFINED)
