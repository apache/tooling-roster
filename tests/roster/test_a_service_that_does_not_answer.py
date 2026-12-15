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
"""What the roster answers where a service it asks does not answer: the board records feed, which the record's first
read seeds from (`feed.seed_if_needed`), asked at `board_records.url` where nothing listens."""

from __future__ import annotations


async def test_a_first_read_the_feed_cannot_seed_answers_503_and_names_no_address(authenticated_client) -> None:
    client = await authenticated_client("eve", "admin")

    response = await client.get("/api/roster/record")

    assert response.status_code == 503
    text = await response.get_data(as_text=True)
    assert "cannot answer just now" in text
    assert "127.0.0.1" not in text, "where the feed is asked is the log's, not the reader's"
