"""Delimiter diagnostics use only synthetic account strings."""
import json
import tempfile
import unittest
from pathlib import Path

from accounts_config import audit_accounts


class DeliveryFormatTests(unittest.TestCase):
    def test_triple_dash_checks_declared_slots_without_importing(self):
        base = ['fixture', 'synthetic-password', 'fixture@example.invalid',
                'auth-fixture', 'login-fixture', 'JBSWY3DPEHPK3PXP']
        rows = [base, base[:5] + ['019237'], base[:5],
                ['invalid name', *base[1:]], [*base[:3], 'bad token', *base[4:]],
                [*base[:5], 'bad-factor!'], [base[0], ' ', *base[2:]]]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, 'fixture.txt')
            path.write_text('\n'.join(map('---'.join, rows)), encoding='utf-8')
            result = audit_accounts(path)
        self.assertEqual((result['accepted'], result['rejected']), (0, 7))
        self.assertEqual([item['code'] for item in result['issues']], [
            'DELIVERY_STRUCTURE_VALID_NOT_IMPORTED', 'DELIVERY_STRUCTURE_VALID_NOT_IMPORTED',
            'DELIVERY_FIELD_COUNT', 'DELIVERY_IDENTITY_FORMAT', 'DELIVERY_TOKEN_FORMAT',
            'DELIVERY_FACTOR_FORMAT', 'DELIVERY_EMPTY_FIELD',
        ])
        self.assertEqual([item['factor_shape'] for item in result['issues'][:2]],
                         ['BASE32_LIKE', 'NUMERIC_CODE_LIKE'])
        printed = json.dumps(result)
        for field in [*base, '019237']:
            self.assertNotIn(field, printed)

    def test_structure_only_accepts_valid_delivery_and_rejects_duplicates(self):
        delivery = 'Fixture---synthetic-password---example@example.invalid---auth-marker---login-marker---019237'
        reference_row = '@fixture:<X_PASSWORD_REF>:example@example.invalid:-/-/-/-/-/-'
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, 'fixture.txt')
            path.write_text(delivery, encoding='utf-8')
            result = audit_accounts(path, structure_only=True)
            self.assertEqual((result['accepted'], result['rejected']), (1, 0))
            self.assertEqual(result['mode'], 'structure_only')
            self.assertEqual(result['delivery_records'], [{
                'line': 1, 'outer_fields': 6, 'format': 'DELIVERY_6_TRIPLE_DASH',
                'code': 'DELIVERY_STRUCTURE_VALID_NOT_IMPORTED', 'factor_shape': 'NUMERIC_CODE_LIKE',
            }])
            for secret in delivery.split('---'):
                self.assertNotIn(secret, json.dumps(result))
            for rows in ([delivery, reference_row], [reference_row, delivery], [delivery, delivery]):
                with self.subTest(delivery_first=rows[0] == delivery):
                    path.write_text('\n'.join(rows), encoding='utf-8')
                    result = audit_accounts(path, structure_only=True)
                    self.assertEqual((result['accepted'], result['rejected']), (1, 1))
                    self.assertEqual(result['issues'][0]['code'], 'DUPLICATE_LOGIN')
            path.write_text(delivery.replace('019237', 'not-a-factor!'), encoding='utf-8')
            result = audit_accounts(path, structure_only=True)
            self.assertEqual((result['accepted'], result['rejected']), (0, 1))
            self.assertEqual(result['issues'][0]['code'], 'DELIVERY_FACTOR_FORMAT')

    def test_delivery_shapes_are_diagnosed_but_never_accepted(self):
        prefix = 'fixture----private-fixture-pass----fixture@example.invalid----'
        rows = [
            prefix + 'mail----mail-token----mail-client----seed----phone----token',
            prefix + '无密码||seed----csrf----token',
            prefix + 'mail|refresh|client|seed----csrf----token',
            prefix + 'ambiguous----tail1----tail2----tail3',
            prefix + 'mail|refresh||seed----csrf----token',
            prefix + 'mail|refresh|client|seed----csrf|extra----token',
        ]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, 'fixture.txt')
            path.write_text('\n'.join(rows), encoding='utf-8')
            result = audit_accounts(path)
        self.assertEqual((result['accepted'], result['rejected']), (0, 6))
        self.assertEqual(
            [(i['line'], i['code'], i['outer_fields'], i['fourth_pipe_fields'], i['format']) for i in result['issues']],
            [(1, 'DELIVERY_SHAPE_ONLY', 9, 1, 'DELIVERY_9'),
             (2, 'DELIVERY_SHAPE_ONLY', 6, 3, 'DELIVERY_6_NO_MAIL_PASSWORD'),
             (3, 'DELIVERY_SHAPE_ONLY', 6, 4, 'DELIVERY_6_MAIL_BUNDLE'),
             (4, 'DELIVERY_SHAPE_UNKNOWN', 7, 1, None),
             (5, 'DELIVERY_SHAPE_UNKNOWN', 6, 4, None),
             (6, 'DELIVERY_SHAPE_UNKNOWN', 6, 4, None)],
        )
        printed = json.dumps(result)
        for secret in ('private-fixture-pass', 'fixture@example.invalid', 'mail-token', 'seed', 'refresh'):
            self.assertNotIn(secret, printed)

    def test_observed_seven_fields_are_classified_without_guessing_roles(self):
        fields = ['fixture', 'synthetic-pass', 'fixture@example.invalid',
                  'synthetic-mail', '12ab' * 10, '34cd' * 16, 'JBSWY3DPEHPK3PXP']
        malformed = fields.copy()
        malformed[-1] = 'invalid-seed-shape-0000'
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, 'fixture.txt')
            path.write_text('\n'.join(map('----'.join, (fields, malformed))), encoding='utf-8')
            result = audit_accounts(path)
        self.assertEqual((result['accepted'], result['rejected']), (0, 2))
        first, second = result['issues']
        self.assertEqual(first, {'line': 1, 'code': 'DELIVERY_LAYOUT_UNCONFIRMED',
                                'outer_fields': 7, 'fourth_pipe_fields': 1,
                                'format': 'DELIVERY_7_OBSERVED'})
        self.assertEqual(second['code'], 'DELIVERY_SHAPE_UNKNOWN')
        for value in fields:
            self.assertNotIn(value, json.dumps(result))


if __name__ == '__main__':
    unittest.main()
