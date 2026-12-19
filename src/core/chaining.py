# chaining.py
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

"""UI-independent response variable extraction for request chaining."""

from dataclasses import dataclass
import json

from .assertions import lookup_json_path
from .http_client import ResponseData

EXTRACTION_SOURCES = ('json_path', 'header')


@dataclass
class ExtractionRule:
    """Rule describing a value to extract from a response into an environment variable."""

    source: str
    field_name: str
    variable_name: str
    is_secret: bool = False


@dataclass
class ExtractionResult:
    """Outcome of applying a single ExtractionRule."""

    rule: ExtractionRule
    found: bool
    value: str = ''
    message: str = ''


def extract_variable(response: ResponseData, rule: ExtractionRule) -> ExtractionResult:
    """Extract a single value from response according to rule."""
    var_name = rule.variable_name.strip()
    field = rule.field_name.strip()
    if not var_name:
        return ExtractionResult(rule=rule, found=False, message='Variable name is empty.')
    if not field:
        return ExtractionResult(rule=rule, found=False, message='Field name is empty.')

    if rule.source == 'header':
        target_lower = field.lower()
        for key, value in response.headers:
            if key.lower() == target_lower:
                return ExtractionResult(rule=rule, found=True, value=value, message='Extracted header.')
        return ExtractionResult(rule=rule, found=False, message=f'Header "{field}" not found.')

    if rule.source == 'json_path':
        try:
            parsed = json.loads(response.body_text)
        except json.JSONDecodeError:
            return ExtractionResult(rule=rule, found=False, message='Response body is not valid JSON.')
        found, resolved = lookup_json_path(parsed, field)
        if not found:
            return ExtractionResult(rule=rule, found=False, message=f'JSON path "{field}" not found.')
        value = json.dumps(resolved) if isinstance(resolved, (dict, list)) else str(resolved)
        return ExtractionResult(rule=rule, found=True, value=value, message='Extracted JSON value.')

    return ExtractionResult(rule=rule, found=False, message=f'Unsupported source: {rule.source}')


def extract_variables(
    response: ResponseData,
    rules: list[ExtractionRule],
) -> list[ExtractionResult]:
    """Apply a list of extraction rules to an HTTP response."""
    return [extract_variable(response, rule) for rule in rules]
