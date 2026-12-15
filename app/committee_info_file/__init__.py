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

"""committee-info.txt and committee-info.yaml as files: what they hold (`model`, `sections`), reading
them (`parser`), writing them back (`serializer`), and what the secretary's apply asks of them before it
writes (`holdings`).

Shared code, until BAT core stops writing committee-info in phase 2 and this moves into the roster.
Nothing here imports BAT core or a service: only the shared `app.indentation`, `app.slugs` and
`app.text_sections`.
"""
