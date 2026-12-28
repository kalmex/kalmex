"""Region and money accepts valid IANA zones and product country codes."""
import zoneinfo
from unittest import TestCase

from services.workspace_settings import SettingsError, clean_changes, from_row, valid_zone


class LocationChecks(TestCase):
    def test_every_iana_zone_is_accepted(self):
        names = zoneinfo.available_timezones() | {'UTC'}
        self.assertGreater(len(names), 300)
        for name in names:
            self.assertTrue(valid_zone(name), name)

    def test_zones_the_picker_offers_are_accepted_with_their_country(self):
        for zone, country in (('Asia/Jerusalem', 'IL'), ('America/New_York', 'US'), ('America/Los_Angeles', 'US'),
                              ('Asia/Kathmandu', 'NP'), ('Pacific/Chatham', 'NZ'), ('Australia/Lord_Howe', 'AU'),
                              ('America/Argentina/Buenos_Aires', 'AR'), ('Pacific/Kiritimati', 'KI')):
            self.assertEqual(clean_changes({'timezone': zone, 'country': country}), {'timezone': zone, 'country': country})

    def test_country_code_is_normalised_and_checked(self):
        self.assertEqual(clean_changes({'country': 'np'}), {'country': 'NP'})
        self.assertEqual(clean_changes({'country': None}), {'country': None})
        for bad in ('USA', 'U', '1A', 'Israel'):
            with self.assertRaises(SettingsError):
                clean_changes({'country': bad})

    def test_unknown_zone_is_refused(self):
        for bad in ('Mars/Olympus', 'Israel - Jerusalem', '', None, 'new york'):
            with self.assertRaises(SettingsError):
                clean_changes({'timezone': bad})

    def test_saved_shape_is_unchanged(self):
        s = from_row('w1', {'timezone': 'Asia/Jerusalem', 'country': 'IL'})
        self.assertEqual((s.timezone, s.country), ('Asia/Jerusalem', 'IL'))
        shown = s.public()
        self.assertEqual((shown['timezone'], shown['country']), ('Asia/Jerusalem', 'IL'))
