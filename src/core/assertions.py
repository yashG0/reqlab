# assertions.py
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

"""UI-independent automated response assertions."""

from dataclasses import dataclass
import json
from typing import Any

from .http_client import ResponseData

ASSERTION_TARGETS = ('status', 'body', 'header', 'json_path', 'elapsed_ms')
ASSERTION_OPERATORS = ('equals', 'contains', 'not_contains', 'less_than', 'exists')


@dataclass
class AssertionRule:
    """A single assertion rule to evaluate against a ResponseData object."""

    target: str
    operator: str
    expected: str = ''
    field_name: str = ''


@dataclass
class AssertionResult:
    """Evaluation outcome for a single AssertionRule."""

    rule: AssertionRule
    passed: bool
    actual: str
    message: str


def lookup_json_path(data: Any, path: str) -> tuple[bool, Any]:
    """Traverse a dot-separated JSON path (supporting dict keys and list indices)."""
    current = data
    for segment in path.split('.'):
        if isinstance(current, dict) and segment in current:
            current = current[segment]
        elif isinstance(current, list) and segment.isdigit():
            idx = int(segment)
            if 0 <= idx < len(current):
                current = current[idx]
            else:
                return False, None
        else:
            return False, None
    return True, current


def evaluate_assertion(response: ResponseData, rule: AssertionRule) -> AssertionResult:
    """Evaluate a single assertion rule against an HTTP response."""
    found = True
    actual_value: Any = ''

    if rule.target == 'status':
        actual_value = str(response.status_code)
    elif rule.target == 'elapsed_ms':
        actual_value = f'{response.elapsed_ms:.2f}'
    elif rule.target == 'body':
        actual_value = response.body_text
    elif rule.target == 'header':
        target_name = rule.field_name.strip().lower()
        found = False
        for key, value in response.headers:
            if key.lower() == target_name:
                actual_value = value
                found = True
                break
    elif rule.target == 'json_path':
        try:
            parsed = json.loads(response.body_text)
        except json.JSONDecodeError:
            return AssertionResult(
                rule=rule,
                passed=False,
                actual='',
                message='Response body is not valid JSON.',
            )
        found, resolved = lookup_json_path(parsed, rule.field_name.strip())
        actual_value = '' if not found else (
            json.dumps(resolved) if isinstance(resolved, (dict, list)) else str(resolved)
        )
    else:
        return AssertionResult(
            rule=rule,
            passed=False,
            actual='',
            message=f'Unsupported assertion target: {rule.target}',
        )

    actual_str = str(actual_value)

    if rule.operator == 'exists':
        passed = found
        msg = 'Exists' if passed else f'{rule.target} "{rule.field_name}" not found'
    elif rule.operator == 'equals':
        passed = found and actual_str == rule.expected
        msg = 'Matched' if passed else f'Expected "{rule.expected}", got "{actual_str}"'
    elif rule.operator == 'contains':
        passed = found and rule.expected in actual_str
        msg = 'Contains expected text' if passed else f'Did not contain "{rule.expected}"'
    elif rule.operator == 'not_contains':
        passed = not found or rule.expected not in actual_str
        msg = 'Did not contain text' if passed else f'Unexpectedly contained "{rule.expected}"'
    elif rule.operator == 'less_than':
        try:
            passed = found and float(actual_str) < float(rule.expected)
            msg = f'{actual_str} < {rule.expected}' if passed else f'{actual_str} is not < {rule.expected}'
        except ValueError:
            passed = False
            msg = f'Cannot compare "{actual_str}" < "{rule.expected}" numerically'
    else:
        passed = False
        msg = f'Unsupported operator: {rule.operator}'

    return AssertionResult(rule=rule, passed=passed, actual=actual_str, message=msg)


def evaluate_assertions(
    response: ResponseData,
    rules: list[AssertionRule],
) -> list[AssertionResult]:
    """Evaluate a list of assertion rules against an HTTP response."""
    return [evaluate_assertion(response, rule) for rule in rules]
