# models.py
#
# Copyright 2026 Yash Gaurkar
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Persistence data models independent of GTK widgets."""

from dataclasses import dataclass, field
from typing import Any

from ..core.request_builder import KeyValueEntry, RequestConfig


@dataclass
class Environment:
    """A named environment with non-secret key-value variables."""

    id: int
    name: str
    variables: dict[str, str] = field(default_factory=dict)
    is_active: bool = False
    created_at: str = ''
    updated_at: str = ''


@dataclass
class Collection:
    """A collection or nested folder for organizing saved requests."""

    id: int
    name: str
    parent_id: int | None = None
    created_at: str = ''
    updated_at: str = ''


@dataclass
class SavedRequest:
    """A persisted HTTP request configuration (non-secret fields only)."""

    id: int | None
    name: str
    method: str = 'GET'
    url: str = ''
    collection_id: int | None = None
    params: list[KeyValueEntry] = field(default_factory=list)
    headers: list[KeyValueEntry] = field(default_factory=list)
    body_mode: str = 'none'
    body: str = ''
    auth_config: dict[str, Any] = field(default_factory=dict)
    created_at: str = ''
    updated_at: str = ''

    def to_request_config(self) -> RequestConfig:
        """Convert to a RequestConfig for editing or execution."""
        return RequestConfig(
            method=self.method,
            url=self.url,
            params=[KeyValueEntry(p.key, p.value, p.enabled) for p in self.params],
            headers=[KeyValueEntry(h.key, h.value, h.enabled) for h in self.headers],
            body_mode=self.body_mode,
            body=self.body,
        )


@dataclass
class HistoryEntry:
    """A recorded execution of an HTTP request."""

    id: int
    method: str
    url: str
    params: list[KeyValueEntry] = field(default_factory=list)
    headers: list[KeyValueEntry] = field(default_factory=list)
    body_mode: str = 'none'
    body: str = ''
    auth_config: dict[str, Any] = field(default_factory=dict)
    status_code: int | None = None
    elapsed_ms: float | None = None
    size_bytes: int | None = None
    error_message: str = ''
    executed_at: str = ''

    def to_request_config(self) -> RequestConfig:
        """Convert back to a RequestConfig so the user can reopen and resend it."""
        return RequestConfig(
            method=self.method,
            url=self.url,
            params=[KeyValueEntry(p.key, p.value, p.enabled) for p in self.params],
            headers=[KeyValueEntry(h.key, h.value, h.enabled) for h in self.headers],
            body_mode=self.body_mode,
            body=self.body,
        )
