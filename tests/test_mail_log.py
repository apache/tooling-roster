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

"""What the roster logs of a mail it sends (`app.mail.deliver`): its Message-Id, and neither its subject nor an
address. A notice's subject names the person it is about, and the log is read on /admin/server-log."""

from __future__ import annotations

import logging
from email.message import EmailMessage

import aiosmtplib

from app import config, mail


def _notice() -> EmailMessage:
    email = EmailMessage()
    email["Subject"] = "[NOTICE] Fay Example (fay) added to Arbustum PMC"
    email["To"] = "fay@example.org"
    email["From"] = "roster@example.org"
    email["Message-Id"] = "<notice-1@example.org>"
    email.set_content("body")
    return email


async def test_a_sent_mail_is_logged_by_its_message_id(app, monkeypatch, caplog) -> None:
    caplog.set_level(logging.INFO, logger="app.mail")

    async def send(*_args: object, **_kwargs: object) -> tuple[dict[str, object], str]:
        return {}, "250 OK"

    monkeypatch.setattr(aiosmtplib, "send", send)
    monkeypatch.setattr(config.get(), "smtp", config.SMTPConfig(host="smtp.example.org"))
    monkeypatch.setattr(config.get().base, "dev_mode", False)
    async with app.app_context():
        await mail.deliver(_notice())

    assert caplog.messages == ["sent email <notice-1@example.org>, response = 250 OK"]


async def test_mail_not_sent_is_logged_by_its_message_id(app, monkeypatch, caplog) -> None:
    caplog.set_level(logging.INFO, logger="app.mail")
    monkeypatch.setattr(config.get(), "smtp", None)
    async with app.app_context():
        for dev_mode in (True, False):
            monkeypatch.setattr(config.get().base, "dev_mode", dev_mode)
            await mail.deliver(_notice())

    for message in caplog.messages:
        assert "Fay Example" not in message and "fay@example.org" not in message, message
        assert "<notice-1@example.org>" in message, message
