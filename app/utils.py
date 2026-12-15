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
"""Running a command, for the svn client (`app.svn`): BAT's own two helpers (apache/tooling-agenda, app/utils.py),
and nothing else of that module."""

from __future__ import annotations

import asyncio


class CommandExecutionError(RuntimeError):
    def __init__(self, returncode: int, output: str) -> None:
        self.returncode = returncode
        self.output = output

    def __str__(self) -> str:
        return self.output


async def run_command(cmd: str, *args: str, stdin: str | None = None) -> str:
    """Run a command asynchronously.

    Arguments:
        cmd (str): the command to run
        *args (str): arguments to pass to the command
        stdin (str | None): optional data to write to the process' stdin, e.g. a
            password passed via ``--password-from-stdin`` instead of argv, where
            it would otherwise be visible to other users on the host and in logs.
    """
    proc = await asyncio.create_subprocess_exec(
        cmd,
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        stdin=asyncio.subprocess.PIPE if stdin is not None else None,
    )

    stdout, stderr = await proc.communicate(input=stdin.encode() if stdin is not None else None)

    # if the proc.communicate() call returns an error
    # print the error out and return an empty string.
    if proc.returncode:
        raise CommandExecutionError(proc.returncode, stderr.decode())
    else:
        output = stdout.decode().strip()
        return output
