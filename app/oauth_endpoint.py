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

"""Where asfquart's `/auth` sends a reader on: a path on this site, or the home page.

asfquart follows `?logout=<uri>` with a redirect, and `?login=<uri>` with a Refresh header once the OAuth
callback comes back. It answers a target it refuses with a 400 - a page of plain text, and for a logout,
after the session has ended. So the query is rewritten before asfquart reads it: a target that is not a
path here, or that asfquart refuses, is the home page. The one redirect that leaves the site on purpose,
the login itself, goes to the OAuth provider and is not touched. BAT does the same (its
app/oauth_endpoint.py).
"""

from __future__ import annotations

import functools
import re
import urllib.parse
from typing import TYPE_CHECKING, Any, Final

import asfquart.generics
import quart

if TYPE_CHECKING:
    from asfquart.base import QuartApp

_NOT_A_PATH: Final = re.compile(r"[\\\x00-\x1f\x7f]")


def same_site_path(target: str) -> str:
    """`target` if it is a path on this site, and otherwise the home page.

    A path starts with exactly one "/". Two, or a "/" and a backslash, are read by a browser as
    another host; a scheme or anything else is not a path at all. It is asked of the target once
    percent-decoded too, since a server or a proxy on the way may decode it before a browser sees it."""
    for spelling in (target, urllib.parse.unquote(target)):
        if not spelling.startswith("/") or spelling.startswith("//") or _NOT_A_PATH.search(spelling):
            return "/"
    return target


def _local_target(name: str, value: str, own_path: str) -> str:
    """`value` as a `login` or `logout` target that asfquart accepts: a path on this site, and not this
    endpoint's own. asfquart's own tests decide what it accepts, so that the two cannot disagree; a target
    either refuses is the home page."""
    if name not in ("login", "logout") or not value:
        return value
    target = same_site_path(value)
    if not asfquart.generics._is_local_redirect(target) or asfquart.generics._is_oauth_endpoint(target, own_path):
        return "/"
    return target


def _local_targets() -> None:
    """Replace the `login` and `logout` targets of this request, so that asfquart reads only ones it accepts."""
    args = quart.request.args
    if "login" not in args and "logout" not in args:
        return
    query = list(args.items(multi=True))
    rewritten = [(name, _local_target(name, value, quart.request.path)) for name, value in query]
    if rewritten != query:
        quart.request.query_string = urllib.parse.urlencode(rewritten).encode("ascii")
        # `args` is parsed once and kept, so it is parsed again from the new query string
        quart.request.__dict__.pop("args", None)


def install(quart_app: QuartApp) -> None:
    oauth_endpoint = quart_app.ensure_async(quart_app.view_functions["oauth_endpoint"])

    @functools.wraps(oauth_endpoint)
    async def answered(*args: Any, **kwargs: Any) -> Any:
        _local_targets()
        return await oauth_endpoint(*args, **kwargs)

    quart_app.view_functions["oauth_endpoint"] = answered
