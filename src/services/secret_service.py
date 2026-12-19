# secret_service.py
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

"""System Secret Service integration using libsecret."""

import logging

logger = logging.getLogger('reqlab.secret_service')

try:
    import gi
    gi.require_version('Secret', '1')
    from gi.repository import Secret

    _SCHEMA = Secret.Schema.new(
        'me.yashgaurkar.ReqLab.Credential',
        Secret.SchemaFlags.NONE,
        {
            'key': Secret.SchemaAttributeType.STRING,
        },
    )
except Exception as exc:  # pragma: no cover - fallback when libsecret unavailable
    Secret = None
    _SCHEMA = None
    logger.warning('Secret Service unavailable: %s', exc)


class SecretService:
    """Stores and retrieves sensitive API credentials via the system keyring."""

    @staticmethod
    def is_available() -> bool:
        return Secret is not None and _SCHEMA is not None

    def store_secret(self, ref_key: str, secret: str, label: str = 'ReqLab Credential') -> bool:
        """Store or update a secret under ref_key."""
        if not self.is_available() or not ref_key:
            return False
        try:
            Secret.password_store_sync(
                _SCHEMA,
                {'key': ref_key},
                Secret.COLLECTION_DEFAULT,
                label,
                secret,
                None,
            )
            return True
        except Exception as exc:
            logger.warning('Failed to store secret "%s": %s', ref_key, exc)
            return False

    def get_secret(self, ref_key: str) -> str | None:
        """Retrieve a stored secret by ref_key, or None if not found."""
        if not self.is_available() or not ref_key:
            return None
        try:
            return Secret.password_lookup_sync(_SCHEMA, {'key': ref_key}, None)
        except Exception as exc:
            logger.warning('Failed to look up secret "%s": %s', ref_key, exc)
            return None

    def delete_secret(self, ref_key: str) -> bool:
        """Delete a stored secret by ref_key."""
        if not self.is_available() or not ref_key:
            return False
        try:
            return bool(Secret.password_clear_sync(_SCHEMA, {'key': ref_key}, None))
        except Exception as exc:
            logger.warning('Failed to delete secret "%s": %s', ref_key, exc)
            return False
