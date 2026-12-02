import contextlib
import io
import json
import os
import unittest
from unittest.mock import call, patch

import admin_fix


class AfricaCatalogTests(unittest.TestCase):
    def test_catalog_is_read_only_even_if_other_inputs_are_supplied(self):
        responses = [
            [{"league": {"id": 20, "name": "CAF Confederation Cup", "type": "Cup"},
              "country": {"name": "World"}, "seasons": [{"year": 2026, "current": True}]}],
            [{"league": {"id": 6, "name": "Africa Cup of Nations", "type": "Cup"},
              "country": {"name": "World"}, "seasons": []}],
        ]
        output = io.StringIO()
        env = {"LEAGUE_CATALOG": "1", "REVERT_URLS": "https://example.com/x",
               "FIX_BROKEN": "apply", "FIX_DRAFT_SLUGS": "1", "SEED_IMPORTANT": "5"}
        with patch.dict(os.environ, env, clear=True), \
                patch.object(admin_fix.sb, "football", side_effect=responses) as api, \
                patch.object(admin_fix.sb, "blogger") as blogger, \
                patch("pathlib.Path.write_text") as save, \
                contextlib.redirect_stdout(output):
            admin_fix.main()
        self.assertEqual(api.call_args_list, [call("leagues", search="CAF"), call("leagues", search="Africa")])
        blogger.assert_not_called()
        save.assert_called_once()
        result = json.loads(save.call_args.args[0])
        self.assertEqual([row["id"] for row in result], [6, 20])
        self.assertEqual(result[1]["current_seasons"], [2026])
        self.assertTrue(output.getvalue().startswith("AFRICA_CATALOG_JSON="))

    def test_empty_original_inputs_are_a_noop(self):
        with patch.dict(os.environ, {}, clear=True), \
                patch.object(admin_fix.sb, "football") as api, \
                patch.object(admin_fix.sb, "blogger") as blogger:
            admin_fix.main()
        api.assert_not_called()
        blogger.assert_not_called()


if __name__ == "__main__":
    unittest.main()
