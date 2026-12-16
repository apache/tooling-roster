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
"""An answer of another service that is not the shape its route writes, said without what it held: pydantic's own
message repeats the input, and an answer of the directory or of the board records feed can name a person, an address
or a resolution's text, which the log does not hold."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pydantic


def described(error: pydantic.ValidationError) -> str:
    """Where in the answer each error is, and what kind it is: `3 errors: [0, 'mail', 0] (string_type), ...`."""
    places = ", ".join(
        f"{list(found['loc'])} ({found['type']})" for found in error.errors(include_input=False, include_url=False)
    )
    return f"{error.error_count()} errors: {places}"
