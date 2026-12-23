"""Checks use generated placeholders. No real credentials are required."""
import unittest

import check_source as check


class SourceChecks(unittest.TestCase):
    def findings(self, text, name="docs/example.md"):
        return "\n".join(m for m in check.issues({name: text.encode()}) if m.startswith(name + ":"))

    def test_generated_inputs_are_ineligible(self):
        for name in ("ChatGPT/vendor/NOTICE", "Gemini/build/test.py", ".env",
                     "Gemini/profile.dpapi", "docs/screenshot.png", "examples/paper.pdf",
                     "ChatGPT/assets/ThirdPartyNotices.txt", "Gemini/credentials.json"):
            with self.subTest(name=name):
                self.assertFalse(check.allowed(name))

    def test_regular_inputs_are_eligible(self):
        for name in ("ChatGPT/main.py", "Gemini/chrome/manifest.json",
                     "Gemini/chrome/folder16.png", "examples/greenhouse/data/day-seven.csv"):
            self.assertTrue(check.allowed(name))

    def test_alerts_do_not_echo_values(self):
        for value in ("sk-" + "X" * 36, "-----BEGIN " + "PRIVATE KEY-----",
                      "https://gemini.google.com/app/" + "b" * 16, "tunnel_" + "x" * 21,
                      "https://unit-test." + "ngrok-free.dev/mcp",
                      "access_token = " + "Y" * 32):
            output = self.findings(value)
            self.assertIn("example.md:1:", output)
            self.assertNotIn(value, output)

    def test_only_exact_synthetic_windows_paths_are_exempt(self):
        path = next(iter(check.EXAMPLE_PATHS))
        fixture = next(iter(check.FIXTURES))
        self.assertEqual(self.findings(path, fixture), "")
        self.assertIn("Windows user path", self.findings(path))
        self.assertIn("Windows user path", self.findings(path + " extra", fixture))

    def test_links_and_unpinned_requirements_fail(self):
        self.assertIn("outside repository", self.findings("[example](../../out.md)"))
        self.assertIn("missing local link", self.findings("[example](no-doc.md)"))
        self.assertIn("exact versions", self.findings("example==2", "Gemini/requirements-lock.txt"))


if __name__ == "__main__":
    unittest.main()
